#!/usr/bin/env python3
# one MinecraftWorld call through the harness (tau2.worlds.run_call), as HomeWorld's run_call.py.
# Run it with scripts/run_call.sh (the game's interpreter under Xvfb). Offline (no --live) is the free oracle gate.
#   scripts/run_call.sh mc_e05_fence_a --name gate_try # free: oracle and wrong-oracle replay
#   scripts/run_call.sh mc_e05_fence_a --live --name gemini_try # billed: Gemini Live, GPT-6 Luna, ElevenLabs
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

WORLD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORLD / "src" / "runtime"))
import harness_link  # noqa: E402

harness_link.install()

from tau2.worlds import find_world, run_call  # noqa: E402


def use_eleven_key(world) -> None:
    """config/world.yaml run.elevenlabs_key: set ELEVENLABS_API_KEY for this call from the named key in env_file (the
 value is never printed). The harness loaders only fill unset keys, so this one wins."""
    import os
    import re
    spec = ((world.section("run") or {}).get("elevenlabs_key")) or {}
    name, env_file = spec.get("name"), os.environ.get("MCW_ELEVENLABS_ENV_FILE") or spec.get("env_file")
    if env_file and not Path(env_file).is_absolute():
        env_file = str(WORLD / env_file)   # relative to the world folder
    if not name or not env_file or not Path(env_file).is_file():
        return
    for line in Path(env_file).read_text().splitlines():
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)", line)
        if m and m.group(1) == name:
            val = m.group(2).split(" #", 1)[0].strip().strip('"').strip("'")
            if val:
                os.environ["ELEVENLABS_API_KEY"] = val
                os.environ["MCW_ELEVENLABS_KEY_NAME"] = name
            return


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("--set", action="append", default=[], help="a setting, key=value (repeatable)")
    ap.add_argument("--live", action="store_true", help="a real, billed call (Gemini Live)")
    ap.add_argument("--name", default=None)
    ap.add_argument("--model", default=None, help="the Live model (default: config/world.yaml call.model)")
    # the text + vision mode: the agent is a text model (GPT-6 Astra, Azure Responses) given the player's
    # lines as text and a picture of the game screen each turn; no audio (engine/scripts/run_text.py)
    ap.add_argument("--text", action="store_true", help="text + vision mode (with --live: billed, GPT-6 Astra)")
    ap.add_argument("--text-effort", default=None, help="the text agent's reasoning effort (default medium)")
    ap.add_argument("--text-model", default=None, help="the text agent's Azure Responses deployment (default gpt-6-astra)")
    a = ap.parse_args()
    world = find_world(WORLD)
    if not a.text:   # a text call has no voice
        use_eleven_key(world)
    opts = {"model": a.model} if a.model else {}
    if a.text:
        opts.update(text=True, text_effort=a.text_effort, text_model=a.text_model)
    out = run_call(world, a.scenario, a.set, live=a.live, name=a.name, **opts)
    if a.live:
        h = out["outcome"]["headline"]
        rh = (out.get("reach") or {}).get("headline") or {}
        print(json.dumps({"task": out["task"], "level": out["level"], "stages_held": h["stages_held"],
                          "rubrics_yes": h["rubrics_yes"], "ended_by": out["outcome"]["ended_by"],
                          "void": (out.get("reach") or {}).get("void"), "reach_headline": rh,
                          "call_dir": out["call_dir"], "usd": out["outcome"]["cost"]["total_usd"]}))
    else:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
