# an offline CUW user call replayed from a recorded call (nothing billed by default)
"""Replay a recorded ComputerUseWorld call's agent side into the CUW user, tick by tick, offline.

The agent is scripted: each tick it "says" exactly what the recorded agent's released transcript said on that tick
(``events.jsonl`` ``output_transcript_released``), with the recorded speech flag (``ticks.jsonl``). The user is the
world's own ``CuwScreenUser`` built through the world's builder by the world's test kit (``tests/cuw_user_kit.py``):
fake TTS, a scripted line model that replays the recorded user lines in order, and a scripted listener decision
(deterministic, from a hash of the prompt). No model, TTS or VM is called.

Run it once with the main tree and once with the lab tree and compare the digests: the lab copy is proven identical
when they match.

 PY=var/envs/tau2av/bin/python
 # main tree (the editable install)
 env PYTHONNOUSERSITE=1 $PY -s offline_call.py --world <main world> --record <calc dir> --out main.jsonl
 # lab tree
 env PYTHONNOUSERSITE=1 PYTHONPATH=<lab>/harness/src $PY -s offline_call.py --world <lab world>...

With ``--lab-user`` (lab tree only) the lab user is used instead, with whatever live services its environment
names (see ``harness/duplex_user/tools/run_lab_offline.sh``); that mode can be billed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

VOLATILE = ("llm_s", "t_llm", "latency", "_ms", "tts_s", "seconds", "t_tts", "wall", "perf", "elapsed", "t_mono")


def scrub(obj):
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in sorted(obj.items()) if not any(s in k for s in VOLATILE)}
    if isinstance(obj, (list, tuple)):
        return [scrub(v) for v in obj]
    if isinstance(obj, float):
        return round(obj, 4)
    return obj


def load_record(calc: Path):
    heard = defaultdict(str)
    for line in open(calc / "events.jsonl"):
        e = json.loads(line)
        if e["kind"] == "output_transcript_released":
            heard[e["tick"]] += e["payload"].get("text") or ""
    speech = {}
    for line in open(calc / "ticks.jsonl"):
        r = json.loads(line)
        speech[r["tick"]] = bool((r.get("agent") or {}).get("contains_speech"))
    user_lines = []
    for line in open(calc / "events.jsonl"):
        e = json.loads(line)
        if e["kind"] == "user_line" and e["payload"].get("source") == "llm":
            user_lines.append(e["payload"]["text"])
    return heard, speech, user_lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--world", required=True, type=Path)
    ap.add_argument("--record", required=True, type=Path, help="a recorded call's calc dir")
    ap.add_argument("--scenario", default="calc_m3")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--max-ticks", type=int, default=0)
    ap.add_argument("--lab-user", action="store_true", help="use the lab user (lab tree only; may be billed)")
    args = ap.parse_args()

    import os

    if not args.lab_user:
        os.environ["DWO_KEY_FILE"] = ""  # no key file is read in the scripted mode
        os.environ["CALC_ENV_FILE"] = ""
    from tau2.desktop.call import open_call  # noqa: E402
    from tau2.worlds import activate  # noqa: E402

    activate(open_call(args.world).world)
    sys.path.insert(0, str(args.world / "tests"))
    import cuw_user_kit as kit  # noqa: E402

    import tau2  # noqa: E402

    heard, speech, user_lines = load_record(args.record)
    n_ticks = max(speech) + 1
    if args.max_ticks:
        n_ticks = min(n_ticks, args.max_ticks)

    script = [kit.reply(t) for t in user_lines]
    line = kit.ScriptedLine(script)

    def answer(kind: str, prompt: str) -> str:
        h = int(hashlib.sha256(prompt.encode()).hexdigest(), 16)
        if kind == "backchannel":
            return "YES" if h % 11 == 0 else "NO"
        return "YES" if h % 29 == 0 else "NO"

    decision = kit.ScriptedDecision(answer)
    overrides = {}
    if args.lab_user:
        overrides["lab_duplex"] = True
    user, state, plan = kit.build_user(args.scenario, line, decision, overrides=overrides or None)
    drv = kit.Driver(user, state)
    out = open(args.out, "w")
    t0 = time.perf_counter()
    digest = hashlib.sha256()
    for k in range(n_ticks):
        text = heard.get(k) or None
        if text is None and speech.get(k):
            text = ""
        tick = drv.step(text)
        c = tick.chunk
        audio = getattr(c, "audio_content", None) or ""
        row = {
            "tick": k,
            "heard": text,
            "user": {
                "speech": bool(getattr(c, "contains_speech", False)),
                "content": getattr(c, "content", None),
                "audio_sha": hashlib.sha256(audio.encode()).hexdigest()[:16] if audio else None,
                "tool_calls": [tc.name for tc in (getattr(c, "tool_calls", None) or [])],
            },
            "requests": [scrub(getattr(r, "__dict__", {"repr": repr(r)})) for r in tick.requests],
            "events": sorted((scrub(e) for e in tick.events), key=lambda e: json.dumps(e, sort_keys=True, default=str)),  # the two listener checks run in parallel threads, so their order varies
        }
        s = json.dumps(row, sort_keys=True, default=str)
        digest.update(s.encode())
        out.write(s + "\n")
    out.close()
    summary = {
        "tau2": tau2.__file__,
        "world": str(args.world),
        "record": str(args.record),
        "ticks": n_ticks,
        "line_calls": len(line.calls),
        "decision_calls": len(decision.calls),
        "user_speech_ticks": sum(1 for _ in open(args.out) if json.loads(_)["user"]["speech"]),
        "digest": digest.hexdigest(),
        "wall_s": round(time.perf_counter() - t0, 1),
    }
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
