# score a Pedestrian world call record again with the current scorer (offline), with the door points the call used
"""    $PY scripts/rescore.py <call>/record [...]"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    from tau2.worlds import activate, load_world

    activate(load_world(ROOT))
    from pedestrianworld.call.scoring import score
    from pedestrianworld.call.task import load_task

    for a in sys.argv[1:]:
        rec = Path(a)
        setup = json.loads((rec / "setup.json").read_text())
        task = load_task(Path(setup["task_file"]))
        for d in setup.get("doors_from_city") or []:
            task.places[d["place"]].door = tuple(d["to"])
        out = score(rec, task)
        print(rec, out["reach"]["headline"], "VOID" if out["reach"]["void"] else "", out["reach"]["void_reasons"])
        # keep outcome.json's copy of the verdict in step with the new score (run.py writes it at the end)
        oc = rec / "outcome.json"
        if oc.exists():
            o = json.loads(oc.read_text())
            if o.get("void") != out["reach"]["void"]:
                o["void"] = out["reach"]["void"]
                oc.write_text(json.dumps(o, indent=1))
