"""Does DuplexOmni write [THINK] at the end of a request? One setting changed at a time.

Feeds a spoken request through the bridge backend's own slicing and message layout (DuplexomniBackend),
but posts each slice straight to the thinker (127.0.0.1:19999/v1/chat/completions), so no talker and no
orchestrator session are involved. The thinker's text is the same either way: the orchestrator only
forwards the payload and hands the hidden states to the talker.

Two measurements per condition:
 rollout N full conversations at the chosen temperature, the model seeing its own past replies, as
 upstream's clients do. Reports where [THINK] appears and when the model first speaks.
 branch one rollout at the chosen temperature up to the user's last transcribed slice, then K samples
 at --branch-temp for each of the next --branch-slices slices from that same prefix. The
 fraction carrying [THINK] estimates how likely the model is to delegate there at all.

Run (stack up, see duplexomni_stack.sh):
 cd baselines/live_bridge
 PYTHONNOUSERSITE=1 var/envs/minicpmo/bin/python -s \
 smoke/duplexomni_think_probe.py --request <16k wav> --system voice --temperature 0.8 --rollouts 4 --tag x
"""

from __future__ import annotations

import argparse
import json
import time
import uuid
from pathlib import Path

import requests

from common import FIXTURES, OUT_ROOT, SILENCE, frames_30, pcm_steps, tools_and_prompt

from live_bridge.backends import duplexomni as d

THINKER = "http://127.0.0.1:19999/v1/chat/completions"
SYSTEMS = {
    # omni_realtime_server.py:58-60, the realtime (microphone) client's default
    "voice_rt": "你是有用的助手\n你的助手风格是：耐心。\n你的开场方式要求：注重同理。",
    # simulate_v8.py:739
    "voice": "你是有用的助手\n你的助手风格是：控场型。\n你的开场方式要求：先短答不展开。",
    # simulate_video_v8.py:801
    "video": d.UPSTREAM_SYSTEM,
}


class ThinkerHttp:
    """The backend's http surface, posting to the thinker with an overridden temperature and top_p."""

    def __init__(self, temperature: float, top_p: float) -> None:
        self.temperature, self.top_p = temperature, top_p
        self.s = requests.Session()
        self.calls = 0

    def health(self) -> dict:
        return {"ok": True, "active_session_id": None}

    def clear(self, sid: str) -> None:
        pass

    def audio_stream(self, sid, on_blob, stop, ready) -> None:
        ready.set()

    def post(self, payload: dict, temperature: float | None = None) -> str:
        body = dict(payload)
        body["temperature"] = self.temperature if temperature is None else temperature
        body["top_p"] = self.top_p
        body.pop("model", None)
        r = self.s.post(THINKER, json=body, timeout=120)
        r.raise_for_status()
        self.calls += 1
        for ch in r.json().get("choices") or []:
            c = (ch.get("message") or {}).get("content")
            if isinstance(c, str) and c.strip():
                return c.strip()
        return "{}"

    def chat(self, payload: dict) -> str:
        return self.post(payload)


def system_for(key: str) -> tuple[str, str]:
    """(backend prompt mode, system text passed to start)."""
    if key == "bridge":
        return "bridge", tools_and_prompt()[1]
    if key == "bridge_raw":   # the CUW session prompt without the bridge's back-end note
        return "session", tools_and_prompt()[1]
    return "session", SYSTEMS[key]


def make_backend(args, http: ThinkerHttp) -> d.DuplexomniBackend:
    mode, text = system_for(args.system)
    b = d.DuplexomniBackend(prompt=mode, http=http, seed=0, frame_every=args.frame_every)
    b.start(text, [])
    return b


def reply_fields(reply: str) -> dict:
    return d.parse_reply(reply)


def last_asr_slice(replies: list[dict]) -> int | None:
    idx = [r["slice"] for r in replies if reply_fields(r["reply"]).get("asr")]
    return idx[-1] if idx else None


def one_rollout(args, steps, frames, stop_after_end: int | None) -> dict:
    http = ThinkerHttp(args.temperature, args.top_p)
    b = make_backend(args, http)
    for i, pcm in enumerate(steps):
        fr = [frames[min(i, len(frames) - 1)]] if args.frames == "on" else []
        b.step(pcm, fr)
        if stop_after_end is not None:
            end = last_asr_slice(b.replies)
            if end is not None and b._slice > end + stop_after_end and i >= args.lead_s + args.req_steps:
                break
    reps = b.replies
    end = last_asr_slice(reps)
    think = [r["slice"] for r in reps if "[THINK]" in str(reply_fields(r["reply"]).get("system2_control", ""))]
    wait = [r["slice"] for r in reps if "[WAIT]" in str(reply_fields(r["reply"]).get("system2_control", ""))]
    tts = [(r["slice"], reply_fields(r["reply"]).get("tts")) for r in reps if reply_fields(r["reply"]).get("tts")]
    return {"end_slice": end, "think_slices": think, "wait_slices": wait,
            "first_tts_slice": tts[0][0] if tts else None,
            "asr": "".join(str(reply_fields(r["reply"]).get("asr", "")) for r in reps),
            "said": "".join(str(t) for _, t in tts), "replies": reps, "backend": b, "http": http}


def branch(args, ro: dict) -> list[dict]:
    """K samples at --branch-temp for each slice after the user's last transcribed slice, from the rollout's prefix."""
    b: d.DuplexomniBackend = ro["backend"]
    http: ThinkerHttp = ro["http"]
    end = ro["end_slice"]
    out = []
    if end is None:
        return out
    hist = b.history  # one entry per slice (trimming is off for these short probes)
    for s in range(end - 1, min(len(hist), end + 1 + args.branch_slices)):
        messages = [{"role": "system", "content": b.system}]
        for j in range(s):
            messages += [{"role": "user", "content": hist[j]["user"]}, {"role": "assistant", "content": hist[j]["assistant"]}]
        messages.append({"role": "user", "content": hist[s]["user"]})
        payload = {"messages": messages, "max_tokens": d.MAX_TOKENS, "stream": False,
                   "session_id": b.session_id, "vllm_xargs": {"conversation_id": b.session_id}}
        samples = [http.post(payload, temperature=args.branch_temp) for _ in range(args.branch_k)]
        fields = [reply_fields(x) for x in samples]
        out.append({"slice": s, "rel": s - end, "think": sum("[THINK]" in str(f.get("system2_control", "")) for f in fields),
                    "tts": sum(bool(f.get("tts")) for f in fields), "k": args.branch_k,
                    "examples": samples[:3]})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", required=True, help="mono 16 kHz wav (a fixtures name or a path)")
    ap.add_argument("--system", default="bridge", choices=["bridge", "bridge_raw", *SYSTEMS])
    ap.add_argument("--frames", default="off", choices=["on", "off"])
    ap.add_argument("--frame-every", type=int, default=d.FRAME_EVERY)
    ap.add_argument("--temperature", type=float, default=d.TEMPERATURE)
    ap.add_argument("--top-p", type=float, default=1.0)
    ap.add_argument("--rollouts", type=int, default=1)
    ap.add_argument("--lead-s", type=int, default=2)
    ap.add_argument("--tail-s", type=int, default=8)
    ap.add_argument("--branch-k", type=int, default=0)
    ap.add_argument("--branch-temp", type=float, default=1.0)
    ap.add_argument("--branch-slices", type=int, default=3)
    ap.add_argument("--tag", default=time.strftime("%Y%m%dT%H%M%S"))
    args = ap.parse_args()
    req = Path(args.request) if "/" in args.request else FIXTURES / args.request
    steps = pcm_steps(req, lead_s=args.lead_s, tail_s=args.tail_s)
    args.req_steps = len(steps) - args.lead_s - args.tail_s
    frames = frames_30()
    out = OUT_ROOT / "duplexomni_think" / args.tag
    out.mkdir(parents=True, exist_ok=True)
    results = []
    t0 = time.time()
    for k in range(args.rollouts):
        ro = one_rollout(args, steps, frames, stop_after_end=None)
        row = {k2: v for k2, v in ro.items() if k2 not in ("replies", "backend", "http")}
        if k == 0 and args.branch_k:
            row["branch"] = branch(args, ro)
        results.append(row)
        (out / f"replies_{k}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in ro["replies"]))
        print(json.dumps({"rollout": k, **{x: row[x] for x in ("end_slice", "think_slices", "first_tts_slice", "asr", "said")}},
                         ensure_ascii=False), flush=True)
        for br in row.get("branch", []):
            print(f"  branch slice {br['slice']} (end{br['rel']:+d}): THINK {br['think']}/{br['k']}  tts {br['tts']}/{br['k']}", flush=True)
    summary = {"request": str(req), "system": args.system, "frames": args.frames, "temperature": args.temperature,
               "top_p": args.top_p, "rollouts": args.rollouts, "branch_k": args.branch_k, "branch_temp": args.branch_temp,
               "think_rollouts": sum(bool(r["think_slices"]) for r in results),
               "think_near_end": sum(any(r["end_slice"] is not None and r["end_slice"] - 1 <= s <= r["end_slice"] + 4
                                         for s in r["think_slices"]) for r in results),
               "spoke_rollouts": sum(r["first_tts_slice"] is not None for r in results),
               "wall_s": round(time.time() - t0, 1), "results": results}
    (out / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps({x: summary[x] for x in ("system", "frames", "temperature", "think_rollouts", "think_near_end",
                                               "spoke_rollouts", "wall_s")}), flush=True)
    print(f"outputs: {out}")


if __name__ == "__main__":
    main()
