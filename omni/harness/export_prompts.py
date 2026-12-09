"""Export the harness's composed prompts so other runners use them instead of their own.

The harness already layers generic + world policy (+ scenario for the user side) and applies the
settings. A runner that writes its own system prompt is a second source of truth that drifts: the
MineStudio episodes were driven by a 150 word hand rolled prompt while a 700 word world policy
sat unused in the world folder.
"""
import json, sys
from dataclasses import fields
from pathlib import Path

from tau2.worlds import build_prompts, find_world, load_tools, resolve_settings

world_name = sys.argv[1] if len(sys.argv) > 1 else "minecraftworld"
scenario = sys.argv[2] if len(sys.argv) > 2 else "task1_scenario1"
overrides = sys.argv[3].split(",") if len(sys.argv) > 3 and sys.argv[3] else []
out = Path(sys.argv[4] if len(sys.argv) > 4 else "var/prompts")
out.mkdir(parents=True, exist_ok=True)

w = find_world(world_name)
settings = resolve_settings(w, overrides)
p = build_prompts(w, scenario, settings)
tools = load_tools(w, settings)

written = {}
for f in fields(p):
    v = getattr(p, f.name)
    if isinstance(v, str) and v.strip():
        path = out / f"{f.name}.md"
        path.write_text(v)
        written[f.name] = {"file": str(path), "chars": len(v)}

(out / "meta.json").write_text(json.dumps({
    "world": w.name, "scenario": scenario, "mode": getattr(p, "mode", None),
    "settings": {k: v for k, v in settings.items()},
    "agent_tools": [t["name"] for t in tools.agent],
    "written": written,
}, indent=1, default=str))
print(json.dumps({"written": written,
                  "agent_tools": [t["name"] for t in tools.agent]}, indent=1))
