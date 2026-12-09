#!/usr/bin/env python3
# rescore a call's duplex cues (D1 to D5) from its record with the task file as it is now
# (a scorer pattern fixed after the call). Records are not edited in place: the first rescore keeps the engine's
# stages.json as stages_orig.json; reach.json is rewritten from the new stages.json.
#   python scripts/rescore.py experiments <run>
from __future__ import annotations

import json
import sys
from pathlib import Path

WORLD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORLD / "src"))
sys.path.insert(0, str(WORLD / "src" / "runtime"))
import harness_link  # noqa: E402

harness_link.install()
import tasks_mc as T  # noqa: E402

ENGINE = Path(__import__("os").environ.get("MCW_ENGINE_ROOT", str(Path(__file__).resolve().parents[1] / "engine")))
sys.path.insert(0, str(ENGINE))
from harness import stages as V  # noqa: E402

DUPLEX = ("side_speech", "background_speech", "barge_in", "backchannel", "pause")


def main() -> int:
    from tau2.worlds import find_world
    import importlib
    world = find_world(WORLD)
    from tau2.worlds import activate
    activate(world)
    run = importlib.import_module("minecraftworld.runtime.run")
    root, name = Path(sys.argv[1]), sys.argv[2]
    for rec in sorted(root.glob(f"scenarios/*/*/{name}/record")):
        if not (rec / "reach.json").is_file():
            continue
        tid = rec.parents[2].name
        task = T.to_engine(T.load(tid))
        tr = [json.loads(l) for l in (rec / "transcript.jsonl").read_text().splitlines()]
        cues = {}
        for l in (rec / "events.jsonl").read_text().splitlines():
            e = json.loads(l)
            if e.get("kind") == "cue" and e.get("id"):
                cues[e["id"]] = e
        orig = rec / "stages_orig.json"
        st = json.loads((orig if orig.is_file() else rec / "stages.json").read_text())
        call = type("C", (), {"transcript": tr})()
        changed = []
        for r in st["rubrics"]:
            c = next(x for x in task["cues"] if x["id"] == r["cue"])
            cr = cues.get(c["id"]) or {}
            if c["type"] not in DUPLEX or not cr.get("fired"):
                continue
            new = V.duplex_verdict(c, cr, None, call)
            if bool(new.get("yes")) != bool(r.get("yes")):
                changed.append(f"{r['id']} {r['type']}: {r.get('yes')} -> {new.get('yes')}")
            r.update(new)
        if changed:
            if not orig.is_file():
                (rec / "stages.json").rename(orig)
            st["rubric_score"] = sum(bool(r.get("yes")) for r in st["rubrics"])
            st["all_rubrics"] = st["rubric_score"] == len(st["rubrics"])
            st["rescored"] = "scripts/rescore.py: duplex cues from the record with the current task file"
            (rec / "stages.json").write_text(json.dumps(st, indent=1, default=str))
            run.write_reach(world, rec)
            print(tid, "; ".join(changed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
