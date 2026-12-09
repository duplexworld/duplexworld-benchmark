"""Memory soak: a backend stepped for N one-second units of looped real speech and screen frames, as in a 10 minute call.

Reports peak CUDA memory and step times; stops at the first error. Usage: soak.py gander|venus [--units 620] [--opt k=v]
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from common import BRIDGE_PARENT, OUT_ROOT, SILENCE, frames_30, pcm_steps, step_stats, tools_and_prompt, FIXTURES

sys.path.insert(0, str(BRIDGE_PARENT))

import torch  # noqa: E402

from live_bridge.backends import ToolCall, load_backend  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("backend", choices=["gander", "venus"])
    ap.add_argument("--units", type=int, default=620)
    ap.add_argument("--opt", action="append", default=[])
    args = ap.parse_args()
    opts = dict(o.split("=", 1) for o in args.opt)
    out = OUT_ROOT / f"soak_{args.backend}"
    out.mkdir(parents=True, exist_ok=True)
    tools, prompt = tools_and_prompt()
    be = load_backend(args.backend, **opts)
    be.start(prompt, tools if args.backend == "gander" else tools)
    speech = pcm_steps(FIXTURES / "speech_30s_16k.wav")
    frames = frames_30()
    # 30 s of speech, then 30 s of silence, repeated: a user who talks, then waits while the agent works
    cycle = speech[:30] + [SILENCE] * 30
    times, peak, err = [], 0, None
    torch.cuda.reset_peak_memory_stats()
    for i in range(args.units):
        t = time.monotonic()
        try:
            events = be.step(cycle[i % len(cycle)], [frames[i % len(frames)]])
        except Exception as e:  # noqa: BLE001
            err = f"unit {i}: {type(e).__name__}: {str(e)[:300]}"
            break
        times.append(time.monotonic() - t)
        for ev in events:
            if isinstance(ev, ToolCall):
                be.tool_result(ev.call_id, ev.name, "ok")
        peak = max(peak, torch.cuda.max_memory_allocated() // 2**20)
        if i % 60 == 0:
            print(json.dumps({"unit": i, "peak_alloc_mib": peak, "step_s": round(times[-1], 3)}), flush=True)
    res = {"backend": args.backend, "opts": opts, "units_done": len(times), "error": err,
           "peak_alloc_mib": peak, "steps": step_stats(times)}
    (out / "soak.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res), flush=True)
    be.close()


if __name__ == "__main__":
    main()
