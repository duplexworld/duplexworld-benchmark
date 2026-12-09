#!/usr/bin/env python3
# validate Minecraft world tasks and show their prompts.
#   python scripts/mc_tasks.py validate config/scenarios/*.yaml # the format, the template, the cue mix, dashes
#   python scripts/mc_tasks.py prompts mc_e05_fence_a # the agent and user system prompts as sent
#   scripts/run_call.sh <id> --name <gate name> # the gate (oracle replay in the real game)
from __future__ import annotations

import argparse
import sys
from pathlib import Path

WORLD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORLD / "src"))
sys.path.insert(0, str(WORLD / "src" / "runtime"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["validate", "prompts"])
    ap.add_argument("items", nargs="+")
    a = ap.parse_args()
    if a.cmd == "validate":
        import tasks_mc as T
        bad = 0
        for it in a.items:
            p = Path(it) if it.endswith(".yaml") else T.task_path(it)
            probs = T.problems(T.load(p), p)
            bad += bool(probs)
            print(f"{p.stem}: {'ok' if not probs else '; '.join(probs)}")
        print(f"{len(a.items) - bad} of {len(a.items)} valid")
        return 1 if bad else 0
    import harness_link
    harness_link.install()
    from tau2.worlds import build_prompts, find_world, resolve_settings
    world = find_world(WORLD)
    s = resolve_settings(world, [])
    for it in a.items:
        pr = build_prompts(world, it, s)
        print(f"=== {it}: agent system prompt\n{pr.agent_system}\n\n=== {it}: user system prompt\n{pr.user_system}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
