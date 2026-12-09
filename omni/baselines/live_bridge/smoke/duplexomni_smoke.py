"""DuplexOmni backend smoke test against a running stack: one spoken request with screen frames, then a
System 2 round trip (backend text injected after [THINK], or after the request if the model never asks).

Needs the stack up first (about 88 GB of the GPU free):
 bash baselines/live_bridge/duplexomni_stack.sh start
Run:
 cd baselines/live_bridge
 PYTHONNOUSERSITE=1 TMPDIR=var/tmp \
 var/envs/minicpmo/bin/python -s smoke/duplexomni_smoke.py
Outputs: smoke/out/duplexomni/<tag>/ (model_audio_24k.wav, events.jsonl, replies.jsonl, summary.json).
No billed call: the backend text is scripted, nothing reaches Luna.
"""

from __future__ import annotations

import argparse
import json
import time
import wave

from common import FIXTURES, OUT_ROOT, SILENCE, AudioOut, Delegate, TextOut, TurnEnd, frames_30, pcm_steps, tools_and_prompt

from live_bridge.backends.duplexomni import DuplexomniBackend

BACKEND_TEXT = {
    "delegate_request_16k.wav": (
        "Done. The file voiceover.wav from /home/user/Studio was imported into Audacity "
        "as a new track named voiceover, 42 seconds long."
    ),
    "delegate_request_general_16k.wav": "Paris tomorrow: light rain in the morning, cloudy afternoon, high 14 C, low 8 C.",
}
INJECT_DELAY_STEPS = 3
AFTER_INJECT_STEPS = 15


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", default="delegate_request_16k.wav")
    ap.add_argument("--prompt", default="bridge", choices=["bridge", "upstream"])
    ap.add_argument("--base-url", default="http://127.0.0.1:21000")
    ap.add_argument("--tag", default=time.strftime("%Y%m%dT%H%M%S"))
    args = ap.parse_args()
    out = OUT_ROOT / "duplexomni" / args.tag
    out.mkdir(parents=True, exist_ok=True)

    tools, system_prompt = tools_and_prompt()
    frames = frames_30()
    steps = pcm_steps(FIXTURES / args.request, lead_s=2, tail_s=12)
    backend = DuplexomniBackend(base_url=args.base_url, prompt=args.prompt, seed=0)
    health = backend.http.health()
    backend.start(system_prompt, tools)
    audio = bytearray()
    texts, delegates, events_log, times = [], [], [], []
    delegate_step = inject_step = None
    i = 0
    try:
        while i < 90:
            base = delegate_step if delegate_step is not None else (len(steps) if i >= len(steps) else None)
            if inject_step is None and base is not None and i >= base + INJECT_DELAY_STEPS:
                backend.inject_backend_text(BACKEND_TEXT[args.request])
                inject_step = i
            if inject_step is not None and i >= inject_step + AFTER_INJECT_STEPS:
                break
            pcm = steps[i] if i < len(steps) else SILENCE
            t0 = time.perf_counter()
            evs = backend.step(pcm, [frames[min(i, len(frames) - 1)]])
            times.append(time.perf_counter() - t0)
            for ev in evs:
                if isinstance(ev, AudioOut):
                    audio += ev.pcm16_24k
                    events_log.append({"step": i, "type": "audio", "samples": len(ev.pcm16_24k) // 2})
                elif isinstance(ev, TextOut):
                    texts.append({"step": i, "text": ev.text})
                    events_log.append({"step": i, "type": "text", "text": ev.text})
                elif isinstance(ev, Delegate):
                    delegates.append({"step": i, "text": ev.text})
                    events_log.append({"step": i, "type": "delegate", "text": ev.text})
                    if delegate_step is None:
                        delegate_step = i
                elif isinstance(ev, TurnEnd):
                    events_log.append({"step": i, "type": "turn_end"})
            events_log.append({"step": i, "type": "metrics", **backend.last_metrics})
            i += 1
        time.sleep(3)
        for ev in backend.step(SILENCE, []):
            if isinstance(ev, AudioOut):
                audio += ev.pcm16_24k
    finally:
        replies = list(backend.replies)
        backend.close()

    with wave.open(str(out / "model_audio_24k.wav"), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(bytes(audio))
    (out / "events.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events_log))
    (out / "replies.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in replies))
    import numpy as np

    arr = np.frombuffer(bytes(audio), dtype="<i2").astype(np.float32)
    summary = {
        "request": args.request, "prompt": args.prompt, "health": health, "steps": i,
        "step_s_mean": round(sum(times) / max(1, len(times)), 3), "step_s_max": round(max(times or [0]), 3),
        "model_audio_s": round(arr.size / 24000, 2), "model_audio_rms": round(float(np.sqrt(np.mean(arr ** 2))) if arr.size else 0.0, 1),
        "said": " ".join(t["text"] for t in texts), "delegates": delegates,
        "delegate_step": delegate_step, "inject_step": inject_step,
        "said_after_inject": " ".join(t["text"] for t in texts if inject_step is not None and t["step"] >= inject_step),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"outputs: {out}")


if __name__ == "__main__":
    main()
