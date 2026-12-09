"""Shared helpers for the backend smoke tests (inputs, VRAM, timing, outputs)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
OUT_ROOT = HERE / "out"
BRIDGE_PARENT = HERE.parent.parent
if str(BRIDGE_PARENT) not in sys.path:
    sys.path.insert(0, str(BRIDGE_PARENT))

from live_bridge.backends.base import (  # noqa: E402
    STEP_BYTES,
    AudioOut,
    Delegate,
    TextOut,
    ToolCall,
    TurnEnd,
)

SILENCE = b"\x00" * STEP_BYTES


def pcm_steps(wav_path: Path, lead_s: int = 0, tail_s: int = 0) -> list[bytes]:
    audio, sr = sf.read(wav_path, dtype="int16")
    if sr != 16000 or audio.ndim != 1:
        raise ValueError(f"{wav_path} must be mono 16 kHz")
    raw = audio.astype("<i2").tobytes()
    if len(raw) % STEP_BYTES:
        raw += b"\x00" * (STEP_BYTES - len(raw) % STEP_BYTES)
    steps = [raw[i:i + STEP_BYTES] for i in range(0, len(raw), STEP_BYTES)]
    return [SILENCE] * lead_s + steps + [SILENCE] * tail_s


def frames_30() -> list[bytes]:
    return [p.read_bytes() for p in sorted((FIXTURES / "frames_30").glob("*.jpg"))]


def tools_and_prompt() -> tuple[list[dict], str]:
    tools = json.loads((FIXTURES / "cuw_studio_tools.json").read_text())
    prompt = (FIXTURES / "cuw_studio_system_prompt.txt").read_text()
    return tools, prompt


def own_gpu_mib() -> int | None:
    """This process's device memory as nvidia-smi reports it (includes CUDA context)."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        ).stdout
    except Exception:
        return None
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 2 and parts[0] == str(os.getpid()):
            return int(parts[1])
    return None


def gpu_snapshot() -> dict:
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=10,
    ).stdout.strip().split(",")
    return {"used_mib": int(out[0]), "total_mib": int(out[1]), "util_pct": int(out[2])}


class GpuSampler:
    """Samples whole-GPU utilization and this process's memory once a second."""

    def __init__(self) -> None:
        self.samples: list[dict] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                snap = gpu_snapshot()
                snap["own_mib"] = own_gpu_mib()
                snap["t"] = time.time()
                self.samples.append(snap)
            except Exception:
                pass
            self._stop.wait(1.0)

    def summary(self) -> dict:
        if not self.samples:
            return {}
        util = [s["util_pct"] for s in self.samples]
        own = [s["own_mib"] for s in self.samples if s.get("own_mib")]
        return {
            "util_pct_mean": round(float(np.mean(util)), 1),
            "util_pct_min": min(util),
            "own_mib_peak": max(own) if own else None,
            "n": len(util),
        }


def torch_mem() -> dict:
    import torch

    return {
        "allocated_peak_mib": round(torch.cuda.max_memory_allocated() / 2**20),
        "reserved_peak_mib": round(torch.cuda.max_memory_reserved() / 2**20),
    }


def step_stats(times: list[float]) -> dict:
    arr = np.asarray(times, dtype=np.float64)
    return {
        "n": int(arr.size),
        "mean_s": round(float(arr.mean()), 4),
        "p50_s": round(float(np.percentile(arr, 50)), 4),
        "p95_s": round(float(np.percentile(arr, 95)), 4),
        "max_s": round(float(arr.max()), 4),
        "over_budget": int((arr > 1.0).sum()),
        "rtf_mean": round(float(arr.mean()) / 1.0, 3),
    }


def describe(event) -> dict:
    if isinstance(event, AudioOut):
        return {"type": "audio", "samples_24k": len(event.pcm16_24k) // 2}
    if isinstance(event, TextOut):
        return {"type": "text", "text": event.text}
    if isinstance(event, ToolCall):
        return {"type": "tool_call", "call_id": event.call_id, "name": event.name, "args": event.args}
    if isinstance(event, Delegate):
        return {"type": "delegate", "text": event.text}
    if isinstance(event, TurnEnd):
        return {"type": "turn_end"}
    return {"type": type(event).__name__}


class Recorder:
    """Keeps every step's events and timing; writes 24 kHz audio and a JSON log."""

    def __init__(self, name: str) -> None:
        self.out = OUT_ROOT / name
        self.out.mkdir(parents=True, exist_ok=True)
        self.steps: list[dict] = []
        self.audio: list[bytes] = []
        self.timeline_audio: list[tuple[int, bytes]] = []

    def add(self, index: int, seconds: float, events: list, extra: dict | None = None) -> None:
        for event in events:
            if isinstance(event, AudioOut):
                self.audio.append(event.pcm16_24k)
                self.timeline_audio.append((index, event.pcm16_24k))
        self.steps.append({"i": index, "step_s": round(seconds, 4),
                           "events": [describe(e) for e in events], **(extra or {})})

    def text(self) -> str:
        return "".join(e["text"] for s in self.steps for e in s["events"] if e["type"] == "text")

    def write(self, stem: str, summary: dict) -> dict:
        wav = self.out / f"{stem}_24k.wav"
        pcm = b"".join(self.audio)
        sf.write(wav, np.frombuffer(pcm, dtype="<i2") if pcm else np.zeros(1, dtype="<i2"), 24000, subtype="PCM_16")
        timeline = self.out / f"{stem}_timeline_24k.wav"
        n = (max((i for i, _ in self.timeline_audio), default=0) + 2) * 24000
        track = np.zeros(n + sum(len(p) // 2 for _, p in self.timeline_audio), dtype=np.int16)
        cursor = 0
        for i, pcm_i in self.timeline_audio:
            chunk = np.frombuffer(pcm_i, dtype="<i2")
            start = max(i * 24000, cursor)  # played as a queue, like the bridge
            track[start:start + len(chunk)] = chunk
            cursor = start + len(chunk)
        sf.write(timeline, track, 24000, subtype="PCM_16")
        summary = {**summary, "text": self.text(), "audio_seconds": round(len(pcm) / 2 / 24000, 2),
                   "wav": str(wav), "timeline_wav": str(timeline)}
        (self.out / f"{stem}.json").write_text(json.dumps({"summary": summary, "steps": self.steps}, indent=1, ensure_ascii=False))
        return summary
