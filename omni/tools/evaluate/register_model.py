#!/usr/bin/env python3
"""Register a new model name with the harness, so every world accepts it (a preview by default, ``--apply`` writes).

Plain version: the harness refuses a model it has no price list or address for, so a model that runs behind the live
bridge has to be written into four small tables once: the harness's list of local-bridge models, and the route tables of
Smart home, Pedestrian and In-car (each world keeps its own copy of the route table, so none of them imports another).
Computer use takes the address and prices on the command line, and Minecraft from an environment variable, so they
need no entry. This script adds the lines for you and prints each change first. It also adds your backend module to
``BACKENDS`` of the live bridge when you pass ``--backend-module``.

  python tools/evaluate/register_model.py --model my-model --port 8800 --backend-module my_model            # preview
  python tools/evaluate/register_model.py --model my-model --port 8800 --backend-module my_model --apply    # write

Prices are USD per million units (the harness's ``prices.gemini_live`` fields). A model that reports its own cost in
micro-dollars (the pattern in ``backends/template_backend.py``) uses the default ``--audio-out 1.0`` with the others 0.
Run it on a clean checkout and commit the result, so the registration travels with your results. Each edit is skipped
when the name is already present, so running it twice is harmless.
"""
from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path

OMNI = Path(__file__).resolve().parents[2]
LIVE_CONFIG = "harness/src/tau2/voice/audio_native/gemini/live_config.py"
ROUTE_TABLES = ["worlds/homeworld/src/runtime/transports.py", "worlds/pedestrianworld/src/call/transports.py",
                "worlds/drivingworld/src/cardrive/transports.py"]
BACKENDS_INIT = "baselines/live_bridge/backends/__init__.py"


def edit_local_models(text: str, model: str) -> str | None:
    if f'"{model}"' in re.search(r"LOCAL_BRIDGE_MODELS: frozenset\[str\] = frozenset\(\{.*?\}\)", text, re.S).group(0):
        return None
    return re.sub(r"(LOCAL_BRIDGE_MODELS: frozenset\[str\] = frozenset\(\{)", rf'\1"{model}", ', text, count=1)


def edit_route_table(text: str, model: str, port: int, prices: dict, note: str) -> str | None:
    m = re.search(r"^BRIDGES: dict = \{\n(.*?)^\}", text, re.S | re.M)
    if not m or f'"{model}":' in m.group(1):
        return None
    args = ", ".join(f"{k}={v}" for k, v in prices.items())
    row = f'    "{model}": ({port}, _prices({args}), "{note}"),\n'
    return text[: m.start(1)] + row + text[m.start(1):]


def edit_backends(text: str, module: str) -> str | None:
    m = re.search(r"^BACKENDS = \((.*?)\)", text, re.M)
    if not m or f'"{module}"' in m.group(1):
        return None
    return text[: m.end(1)] + f', "{module}"' + text[m.end(1):]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True, help="the model name the harness will use (--audio-native-model, --model); letters, digits, dot, dash")
    ap.add_argument("--port", type=int, required=True, help="the port its live bridge listens on (127.0.0.1)")
    ap.add_argument("--backend-module", help="your backend's module name under baselines/live_bridge/backends/ (added to BACKENDS)")
    for k in ("audio_in", "image_in", "text_in", "text_out"):
        ap.add_argument(f"--{k.replace('_', '-')}", type=float, default=0.0)
    ap.add_argument("--audio-out", type=float, default=1.0)
    ap.add_argument("--note", default="local live bridge, priced by the bridge in micro-USD")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: print them)")
    ap.add_argument("--root", default=str(OMNI), help="package root to edit (default: this one)")
    a = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", a.model):
        ap.error("--model: letters, digits, dot, dash only")
    root = Path(a.root)
    prices = dict(audio_in=a.audio_in, image_in=a.image_in, text_in=a.text_in, text_out=a.text_out, audio_out=a.audio_out)
    plan = [(LIVE_CONFIG, lambda t: edit_local_models(t, a.model))]
    plan += [(p, lambda t: edit_route_table(t, a.model, a.port, prices, a.note)) for p in ROUTE_TABLES]
    if a.backend_module:
        plan.append((BACKENDS_INIT, lambda t: edit_backends(t, a.backend_module)))
    changed = 0
    for rel, fn in plan:
        p = root / rel
        if not p.is_file():
            print(f"MISSING {rel}", file=sys.stderr)
            return 2
        old = p.read_text()
        new = fn(old)
        if new is None:
            print(f"unchanged (already registered, or no table found): {rel}")
            continue
        changed += 1
        print(f"--- {rel}")
        for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0):
            if line.startswith(("+", "-")) and not line.startswith(("+++", "---")):
                print("   " + line[:220])
        if a.apply:
            p.write_text(new)
    print(f"\n{changed} file(s) {'written' if a.apply else 'would change (add --apply to write)'}")
    print(f"Computer use needs no entry; Minecraft needs MCW_AGENT_ENDPOINT=ws://127.0.0.1:{a.port}/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
