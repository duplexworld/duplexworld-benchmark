# the prompts and tools a call sends, composed by the harness at both levels and written out for reading
"""What a call sends, written out by the harness's own code, never by hand.

 $PY scripts/compose_prompts.py [--scenario dr-e01] [--out experiments/composed]

writes ``<out>/<scenario>/level-1/`` and ``level-2/`` (the assistant's and the driver's system prompts and
tools as ``tau2.worlds.build_prompts`` and ``load_tools`` give them, and the manifest of every file they came from
with its sha256). $PY is the harness's interpreter (README).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from tau2.worlds import activate, load_world

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT.parents[1] / "harness"

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", default="dr-e01")
    ap.add_argument("--out", default=str(ROOT / "experiments/composed"))
    a = ap.parse_args()
    world = load_world(ROOT)
    activate(world)
    from californiaworld.runtime.run import compose, level_of

    for level, settings in ((1, {"audio_visual": False, "video": True}), (2, {"audio_visual": True, "video": True})):
        c = compose(world, a.scenario, settings)
        out = Path(a.out) / a.scenario / f"level-{level}"
        out.mkdir(parents=True, exist_ok=True)
        (out / "agent_system.md").write_text(c["agent_system"] + "\n")
        (out / "user_system.md").write_text(c["user_system"] + "\n")
        (out / "agent_tools.json").write_text(json.dumps(c["agent_tools"], indent=1) + "\n")
        (out / "user_tools.json").write_text(json.dumps(c["user_tools"], indent=1) + "\n")
        man = {**c["manifest"], "level": level_of(settings)}
        rel = lambda f: str(Path(f).resolve().relative_to(ROOT)) if ROOT in Path(f).resolve().parents else "../../harness/" + str(Path(f).resolve().relative_to(HARNESS))
        man["files"] = {rel(f): h for f, h in man["files"].items()}
        man["tools"] = {rel(f): v for f, v in man["tools"].items()}
        (out / "manifest.json").write_text(json.dumps(man, indent=1) + "\n")
        print(f"level {level}: {out} ({len(c['agent_system'])} and {len(c['user_system'])} characters, {len(c['agent_tools'])} tools)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
