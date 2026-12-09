# Runs the audio metrics (MOS, voice) over every live call on record, cached per call
"""Usage (dwmetrics-audio env; metrics/audio_env/setup.sh):

 cd metrics && PYTHONNOUSERSITE=1 PYTHONPATH=. $ENV/bin/python -s run_audio.py --kind voice --agent gemini... --kind mos   # every world with an adapter, every live call

One JSON per call under <out>/<kind>/<world>/<call>.json (voice also keeps the voiceprints as.npy). A call already
scored is skipped, so the run can be stopped and restarted.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from pathlib import Path

import numpy as np

from dwmetrics.adapters import ADAPTERS
from dwmetrics.paths import REVIEW, resolve

HERE = Path(__file__).resolve().parent
OUT = REVIEW / "audio_metrics"


# where each world's call folders are (relative paths are from the package root)
WORLD_ROOTS = {"computeruseworld": "var/runs/computeruseworld/scenarios",
               "homeworld": "var/runs/homeworld_experiments/scenarios"}


def calls(world_ids=None, agents=None):
    for wid, root in WORLD_ROOTS.items():
        if world_ids and wid not in world_ids:
            continue
        ad = ADAPTERS[wid]
        for c in ad.list_calls(resolve(root)):
            if agents and c["agent"] not in agents:
                continue
            yield wid, ad, {**c, "baseline": c["agent"]}


def safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "__", s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=["mos", "voice"], required=True)
    ap.add_argument("--world", nargs="*")
    ap.add_argument("--agent", nargs="*", help="agent slugs")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--shard", default="0/1", help="i/n: this worker takes every n-th call starting at i")
    a = ap.parse_args()
    if a.kind == "mos":
        from dwmetrics.audio import mos as mod
    else:
        from dwmetrics.audio import voice as mod
    todo = list(calls(a.world, a.agent))
    if a.limit:
        todo = todo[:a.limit]
    si, sn = (int(x) for x in a.shard.split("/"))
    todo = todo[si::sn]
    print(f"{len(todo)} calls", flush=True)
    done = err = 0
    for i, (wid, ad, c) in enumerate(todo):
        tl = None
        try:
            tl = ad.load(Path(c["record"]))
            dst = Path(a.out) / a.kind / wid / f"{safe(tl.call_id)}.json"
            if dst.exists():
                continue
            t = time.time()
            r = mod.score_call(tl)
            emb = r.pop("_emb", None)
            dst.parent.mkdir(parents=True, exist_ok=True)
            if emb is not None:
                np.save(dst.with_suffix(".npy"), emb.astype(np.float32))
            row = {"call_id": tl.call_id, "world": wid, "agent": tl.agent, "baseline": c["baseline"], "task": tl.task,
                   "tag": c.get("tag"), "voice": c.get("voice"), "valid": c.get("valid"), "record": c["record"],
                   "agent_wav": tl.agent_wav, **r}
            dst.write_text(json.dumps(row, indent=1))
            done += 1
            print(f"[{i + 1}/{len(todo)}] {wid} {tl.call_id} {time.time() - t:.1f}s", flush=True)
        except Exception as e:  # one bad call must not stop the run
            err += 1
            print(f"[{i + 1}/{len(todo)}] ERROR {wid} {c['record']}: {e!r}", flush=True)
            traceback.print_exc(file=sys.stdout)
    print(f"done {done}, errors {err}", flush=True)


if __name__ == "__main__":
    main()
