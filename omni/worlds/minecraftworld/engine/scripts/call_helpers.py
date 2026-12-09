#!/usr/bin/env python3
# Helpers shared by the live and text call runners (agent prompt, player persona, call video encode).
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from harness import stages as V  # noqa: E402

SETTINGS = "video_frames"   # the agent gets the game frame with each of her lines (not a 1 fps stream)


def agent_prompt() -> tuple:
    base = (V.FD_HARNESS / "prompts" / "audio_visual" / "agent" / "system_prompt.md").read_text()
    pol = ROOT / "prompts" / "audio_visual" / "world" / "agent" / "world_policy.md"
    return base.replace("{world_policy}", pol.read_text()), [V.FD_HARNESS / "prompts/audio_visual/agent/system_prompt.md", pol]


def persona(task: dict) -> str:
    up = task["user_prompt"]["audio_visual"]
    return "\n".join(["The user is a person on a live call with an AI copilot while playing a survival game.",
                      f"Who they are: {up['role']}.", f"What they want: {up['goal']}", "What they know:"]
                     + [f"- {f}" for f in up["facts"]])


def encode(rec: Path, page: Path, frames: list) -> Path:
    import importlib.util   # by path: the engine adapter puts work/ (with its own build_viewer.py) on sys.path
    spec = importlib.util.spec_from_file_location("mc_build_viewer", ROOT / "scripts" / "build_viewer.py")
    bv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bv)
    stereo_wav = bv.stereo_wav
    page.mkdir(parents=True, exist_ok=True)
    wav = rec / "audio" / "conversation.wav"
    T = max(stereo_wav(rec, wav), frames[-1]["t"])
    from PIL import Image
    out = page / "call.mp4"
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1280x720",
                          "-r", "10", "-i", "-", "-i", str(wav), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                          "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)],
                         stdin=subprocess.PIPE)
    fi, cache = 0, (None, None)
    for i in range(int(T * 10) + 1):
        t = i / 10
        while fi + 1 < len(frames) and frames[fi + 1]["t"] <= t + 1e-6:
            fi += 1
        f = frames[fi]["file"]
        if cache[0] != f:
            cache = (f, Image.open(rec / f).convert("RGB").resize((1280, 720), Image.NEAREST))
        p.stdin.write(cache[1].tobytes())
    p.stdin.close()
    p.wait()
    return out
