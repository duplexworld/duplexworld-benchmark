# one drive from the command line: scripted (offline), replayed, or live (only with the go-ahead)
"""Usage: $PY scripts/run_drive.py <drive id> [--name run_1] [--voice] [--replay <record folder>] [--max-turns n] [--seed n] [--pacing p] [--assistant-delay s] [--highway-alerts off|m,m,m]
 $PY scripts/run_drive.py <drive id> --live (billed: refused without CALIFORNIAWORLD_LIVE_GO_AHEAD=1)

The drives are the scenarios, config/scenarios/<id>.yaml ; the record goes to
experiments/scenarios/<id>/<video or voice>/<name>/record/, as `duplexworld run --world drivingworld
--scenario <id>` writes it. The interpreter is the harness's: with the harness installed the record keeps the prompts
and tools it composes (and --live needs it); src/ is imported as the package `californiaworld`, as the harness's
activate does. --voice is a voice call (the harness's `--set audio_visual=false`). --seed runs it with another traffic seed than the scenario's (a reproduction), kept
in its task.json. Trial pacing: --pacing ease_off or none (02, the city ease-off, in place of config/world.yaml
call.pacing); --assistant-delay 3.5 runs it offline on the wall clock with the scripted assistant answering each request
that many seconds late, as the text calls' model did (no model, no bill). --highway-alerts off (or the metres, 3219,1609,500) in
place of config/world.yaml call.highway_alerts_m (09, the staged freeway alerts; off also switches off the near stages).
"""
import importlib.machinery
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def activate():
    """`import californiaworld` resolves to src/ (the harness's tau2.worlds.activate, done here without it)."""
    spec = importlib.machinery.ModuleSpec("californiaworld", None, is_package=True)
    spec.submodule_search_locations = [str(ROOT / "src"), str(ROOT / "src" / "californiaworld")]   # (the drives' packages, and the map and config modules beside them)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["californiaworld"] = mod
    return mod


if __name__ == "__main__":
    args = sys.argv[1:]
    arg = lambda k: args[args.index(k) + 1] if k in args else None
    # --no-vision: the no-vision baseline, the paper's audio_visual call with video false and the agent's
    # prompts from prompts/no_vision (DWO_AGENT_PROMPT_MODE=no_vision); see runtime.run.no_vision
    if "--no-vision" in args:
        import os
        os.environ["DWO_AGENT_PROMPT_MODE"] = "no_vision"
    activate()
    from californiaworld.runtime.run import run

    settings = {"audio_visual": False} if "--voice" in args else ({"audio_visual": True, "video": False} if "--no-vision" in args else {})
    r = run(ROOT, args[0], settings, live="--live" in args, name=arg("--name"), replay=arg("--replay"),
            max_turns=int(arg("--max-turns")) if arg("--max-turns") else None, seed=int(arg("--seed")) if arg("--seed") else None,
            pacing=arg("--pacing"), assistant_delay_s=float(arg("--assistant-delay")) if arg("--assistant-delay") else None,
            highway_alerts=arg("--highway-alerts"))
    sys.exit(0 if r.get("success") and r.get("replay", {}).get("same", True) else 1)
