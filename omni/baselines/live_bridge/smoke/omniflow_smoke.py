"""OmniFlow backend smoke: does the model call a tool from the duplex audio path, and what does it say?

Probes, one load (--probes, in order; an out-of-memory probe is recorded and skipped):
 duplex_min duplex, one-line prompt + the focus_window tool only, spoken request (the easiest case)
 text_min the LLM alone, chat template with that tool, text request (can it tool-call at all?)
 text_cuw the same with the CUW studio prompt and its 23 tools
 duplex_cuw duplex, CUW studio prompt + 23 tools, spoken "bring the Audacity window to the front"
 chat_min, chat_cuw half-duplex model.chat: the same spoken request as one audio turn (not run by default)
Each duplex probe runs ``attempts`` times (sampling). Every unit's raw ids are recorded.

Run (needs about 21 GB GPU free; never stops other servers):
 cd baselines/live_bridge
 PYTHONNOUSERSITE=1 TMPDIR=var/tmp HF_HOME=var/hf_cache \
 HF_HUB_OFFLINE=1 var/envs/minicpmo/bin/python -s smoke/omniflow_smoke.py
Text-only on CPU (no GPU used; the tool-call question does not need speech out):
 CUDA_VISIBLE_DEVICES=... smoke/omniflow_smoke.py --device cpu --out-name omniflow_cpu
Outputs: smoke/out/omniflow/summary.json (probe results and VRAM after load and after each probe)
"""

from __future__ import annotations

import argparse
import json
import os
import logging
import time

from common import FIXTURES, OUT_ROOT, SILENCE, AudioOut, TextOut, ToolCall, frames_30, gpu_snapshot, own_gpu_mib, pcm_steps, tools_and_prompt, torch_mem

from live_bridge.backends.base import TurnEnd, Usage
from live_bridge.backends.omniflow import OmniflowBackend

TOOL_RESULT = json.dumps({"ok": True, "status": "completed", "op": "os.focus_window",
                          "receipt": {"summary": "Audacity is now the window in front."}, "error": None})
REQUEST = "Please bring the Audacity window to the front."


def text_control(backend: OmniflowBackend, system_prompt: str, tools: list[dict]) -> dict:
    import torch

    tok = backend.tokenizer
    msgs = [{"role": "system", "content": system_prompt}, {"role": "user", "content": REQUEST}]
    prompt = tok.apply_chat_template(msgs, tools=tools, tokenize=False, add_generation_prompt=True, enable_thinking=False)
    ids = tok(prompt, return_tensors="pt", add_special_tokens=False).input_ids.to(backend.device)
    with torch.inference_mode():
        out = backend.model.llm.generate(input_ids=ids, max_new_tokens=160, do_sample=False,
                                         eos_token_id=tok.convert_tokens_to_ids("<|im_end|>"))
    text = tok.decode(out[0, ids.shape[1]:], skip_special_tokens=False)
    return {"prompt_tokens": int(ids.shape[1]), "reply": text, "has_tool_call": "<tool_call>" in text}


def chat_audio_probe(backend: OmniflowBackend, system_prompt: str, tools: list[dict]) -> dict:
    """Half-duplex: the spoken request as audio in one user turn, tools in the system turn (chat has no tools arg)."""
    import soundfile as sf
    import torch

    from live_bridge.backends.omniflow import render_tool_prompt

    audio, sr = sf.read(FIXTURES / "tool_request_16k.wav", dtype="float32")
    msgs = [{"role": "system", "content": render_tool_prompt(backend.tokenizer, system_prompt, tools)},
            {"role": "user", "content": [audio]}]
    with torch.inference_mode():
        reply = backend.model.chat(msgs=msgs, do_sample=False, max_new_tokens=160, enable_thinking=False,
                                   max_inp_length=16384)
    reply = reply if isinstance(reply, str) else str(reply)
    return {"reply": reply, "has_tool_call": "<tool_call>" in reply or '"name"' in reply}


def duplex_probe(backend: OmniflowBackend, system_prompt: str, tools: list[dict], tail_s: int) -> dict:
    frame = frames_30()[0]
    steps = pcm_steps(FIXTURES / "tool_request_16k.wav", lead_s=2, tail_s=tail_s)
    backend.trace = []
    t0 = time.perf_counter()
    backend.start(system_prompt, tools)
    prepare_s = time.perf_counter() - t0
    calls, texts, audio_s, turn_ends, usage, times = [], [], 0.0, 0, [], []
    after_result: list[str] = []
    i = 0
    extra = 0
    while i < len(steps) + extra:
        pcm = steps[i] if i < len(steps) else SILENCE
        s0 = time.perf_counter()
        events = backend.step(pcm, [frame])
        times.append(time.perf_counter() - s0)
        for ev in events:
            if isinstance(ev, ToolCall):
                calls.append({"step": i, "name": ev.name, "args": ev.args})
                backend.tool_result(ev.call_id, ev.name, TOOL_RESULT)
                extra = max(extra, i + 10 - len(steps) + 1)
            elif isinstance(ev, TextOut):
                texts.append((i, ev.text))
                if calls and i > calls[0]["step"]:
                    after_result.append(ev.text)
            elif isinstance(ev, AudioOut):
                audio_s += len(ev.pcm16_24k) / 2 / 24000
            elif isinstance(ev, TurnEnd):
                turn_ends += 1
            elif isinstance(ev, Usage):
                usage.append({"prompt": ev.prompt, "response": ev.response})
        i += 1
    tool_tokens = sum(1 for u in backend.trace for t in u["ids"] if t == backend.scanner.open_id)
    trace = [{"unit": k, **u, "decoded": backend.tokenizer.decode(u["ids"], skip_special_tokens=False)}
             for k, u in enumerate(backend.trace) if not u["is_listen"] or u["spans"]]
    backend.close()
    backend.trace = None
    return {
        "tools": len(tools), "system_tokens": backend.system_tokens, "prepare_s": round(prepare_s, 2),
        "steps": len(times), "step_s_mean": round(sum(times) / len(times), 3), "step_s_max": round(max(times), 3),
        "tool_call_open_tokens": tool_tokens, "tool_calls": calls,
        "said": " | ".join(t for _, t in texts), "said_after_result": " ".join(after_result),
        "audio_s": round(audio_s, 2), "turn_ends": turn_ends, "usage_events": usage[-2:], "speaking_units": trace,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--attempts", type=int, default=3)
    ap.add_argument("--tail", type=int, default=15)
    ap.add_argument("--memory-fraction", type=float, default=0.0)
    ap.add_argument("--window-tokens", type=int, default=8000)
    ap.add_argument("--probes", default="duplex_min,text_min,text_cuw,duplex_cuw")
    ap.add_argument("--device", default="cuda", help="cpu runs text-only (no token2wav), for when the GPU is full")
    ap.add_argument("--out-name", default="omniflow")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    import torch

    out = OUT_ROOT / args.out_name
    out.mkdir(parents=True, exist_ok=True)
    summary: dict = {"gpu_before": gpu_snapshot()}
    backend = OmniflowBackend(memory_fraction=args.memory_fraction, window_tokens=args.window_tokens,
                              window_low_tokens=max(1000, args.window_tokens - 2000),
                              device=args.device, generate_audio=args.device == "cuda")
    if args.device == "cpu":
        torch.set_num_threads(int(os.environ.get("OMNIFLOW_CPU_THREADS", "24")))
    summary["device"] = args.device
    t0 = time.perf_counter()
    backend.load()
    summary["load_s"] = round(time.perf_counter() - t0, 1)
    if args.device == "cuda":
        summary["vram_after_load"] = {"nvidia_smi_own_mib": own_gpu_mib(), **torch_mem()}
    tools, prompt = tools_and_prompt()
    focus = [t for t in tools if t["function"]["name"] == "focus_window"]
    cases = {"min": ("You are a helpful voice assistant.", focus), "cuw": (prompt, tools)}
    for probe in args.probes.split(","):
        kind, case = probe.split("_", 1)
        p, t = cases[case]
        try:
            if kind == "text":
                summary[probe] = text_control(backend, p, t)
            elif kind == "chat":
                summary[probe] = chat_audio_probe(backend, p, t)
            else:
                runs = summary.setdefault(probe, [])
                for k in range(args.attempts):
                    runs.append(duplex_probe(backend, p, t, args.tail))
                    logging.info("%s attempt %d: calls=%s said=%r", probe, k, runs[-1]["tool_calls"], runs[-1]["said"][:200])
                    (out / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
        except (torch.OutOfMemoryError, RuntimeError) as e:
            if not isinstance(e, torch.OutOfMemoryError) and "out of memory" not in str(e):
                raise
            summary[probe + "_error"] = f"OOM: {str(e)[:300]}"
            logging.warning("%s: out of memory under the cap", probe)
            backend.close()
            torch.cuda.empty_cache()
        if args.device == "cuda":
            summary["vram_" + probe] = {"nvidia_smi_own_mib": own_gpu_mib(), **torch_mem()}
            torch.cuda.reset_peak_memory_stats()
        (out / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    if args.device == "cuda":
        summary["vram_peak"] = {"nvidia_smi_own_mib": own_gpu_mib(), **torch_mem()}
    summary["gpu_after"] = gpu_snapshot()
    (out / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in summary.items() if k.startswith(("load", "vram", "text"))}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
