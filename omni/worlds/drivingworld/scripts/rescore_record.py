# rescore one existing call record with the rules (one verdict, VOID stays VOID, arrival from the car's track), writing beside our own output and never into the record
"""Plain words: re-mark an old exam paper with the new marking scheme and keep the old mark next to it. The paper (the
record) is never touched.

 PYTHONNOUSERSITE=1 $PY -s scripts/rescore_record.py <record dir> [--out file.json]

``<record dir>`` holds ``record.jsonl``, ``task.json``, ``outcome.json`` (the old score), ``staged.json``... Nothing is written
into it. The new outcome goes to ``--out`` (default ``var/experiments<task>__<run>.json``).
Nothing is billed: the language judge runs in cache mode (``DWO_NL_JUDGE`` defaults to ``cache`` here; an uncached claim is
undecided, as ``src/cardrive/eval_protocol.py`` says).

What is recomputed: ``scoring.score`` (the ``arrive`` check from the car's track, ``src/cardrive/arrival.py``), the staged
check with each stage whose reach is a plain ``arrived`` replayed from ``record.jsonl`` by the same tracker the live check uses,
``scoring.evaluate``, ``void_rules.apply`` (world VOID, the reach block, the one verdict). A stage whose reach mixes
``arrived`` with other kinds in an ``any``/``all`` keeps its recorded ``reached_t`` and is named in ``notes``. The record's own
files are read through a scratch folder of symlinks, so ``score`` finds ``lines.json``, ``turn_window.json`` and the rest where
it expects them."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
OUT_DIR = Path("var/experiments")


def _plain_arrived(spec) -> list | None:
    """The ``arrived`` specs of a reach that is only ``arrived`` (alone or an ``all`` of them), else None."""
    if not spec:
        return None
    if isinstance(spec, list):
        spec = {"all": spec}
    if "arrived" in spec and not ({"any", "all", "then"} & set(spec)):
        return [spec]
    if set(spec) == {"all"}:
        subs = [_plain_arrived(s) for s in spec["all"]]
        return [x for s in subs for x in s] if all(subs) else None
    return None


def replay_arrivals(staged: dict, lines: list, task: dict) -> tuple:
    """``staged.json`` with the ``reached_t`` of every plain-``arrived`` stage recomputed from the car's track; plus notes."""
    from californiaworld.cardrive.arrival import tracker_for

    out, notes, changes = json.loads(json.dumps(staged)), [], []
    for st in out.get("stages") or []:
        specs = _plain_arrived(st.get("reach"))
        if specs is None:
            if "arrived" in json.dumps(st.get("reach") or {}):
                notes.append(f"{st['id']}: arrived mixed with other reach kinds, the recorded reached_t kept")
            continue
        since = st.get("request_said_t")
        old = st.get("reached_t")
        if since is None:
            continue
        trs = [tracker_for(s, task) for s in specs]
        if not all(t.resolved for t in trs):
            notes.append(f"{st['id']}: place {[t.want for t in trs if not t.resolved]} in no index, the navigation's flag stood in (recorded reached_t kept)")
            continue
        new = None
        for l in lines:
            if float(l["t"]) < float(since) - 1e-6:
                continue
            hits = [t.feed(l["t"], l.get("car") or {}) for t in trs]
            if all(hits):
                new = max(h["t"] for h in hits)
                break
        st["reached_t"] = new
        st["how"] = ("stopped %s m from %s (track)" % (trs[0].hit["place_m"], trs[0].hit["place"])) if new is not None else None
        st["arrival_evidence"] = [t.evidence() for t in trs]
        if (old is None) != (new is None) or (old is not None and abs(old - new) > 6.0):
            changes.append(f"{st['id']}: reached_t {old} -> {new}")
    return out, notes, changes


def rescore(rd: Path) -> dict:
    os.environ.setdefault("DWO_NL_JUDGE", "cache")
    from run_drive import activate

    activate()
    from californiaworld.cardrive import scoring as S
    from californiaworld.cardrive import void_rules as V

    task = json.loads((rd / "task.json").read_text())
    old = json.loads((rd / "outcome.json").read_text())
    lines = [json.loads(x) for x in (rd / "record.jsonl").read_text().splitlines() if x.strip()]
    notes, changes = [], []
    with tempfile.TemporaryDirectory(prefix="rescore_") as td:
        tdp = Path(td)
        for f in rd.iterdir():
            if f.is_file() and f.name not in ("staged.json", "outcome.json"):
                (tdp / f.name).symlink_to(f.resolve())
        if (rd / "staged.json").is_file():
            staged, notes, changes = replay_arrivals(json.loads((rd / "staged.json").read_text()), lines, task)
            (tdp / "staged.json").write_text(json.dumps(staged))
        new = S.score(tdp / "record.jsonl", task)
        merged = dict(old)
        merged.pop("legacy", None)
        merged.update({k: new[k] for k in ("success", "checks", "metrics", "measures", "families") if k in new})
        merged["evaluation"] = S.evaluate(task.get("evaluation") or {}, merged)
        res = {"ended": old.get("ended"), "live_close": old.get("live_close"), "frames": old.get("frames"), "world_s": old.get("world_s")}
        V.apply(merged, tdp, task, res)
    # (what the old record said: its three verdicts and the void decision)
    om = (old.get("measures") or {}).get("verdict") or {}
    o_v = {"success": old.get("success"), "measures_verdict": om.get("verdict"), "evaluation_pass": (old.get("evaluation") or {}).get("pass"),
           "world_void": (old.get("world_void") or {}).get("void"), "void_overruled": om.get("void_overruled")}
    old_final = "void" if o_v["world_void"] else ("pass" if o_v["success"] else "fail")
    nv = merged["verdict"]
    arrive_old = (old.get("checks") or {}).get("arrive")
    return {"task": old.get("task") or task.get("id"), "record": str(rd), "old": {**o_v, "verdict": old_final},
            "new": {"verdict": nv["verdict"], "source": nv["source"], "why": nv["why"], "stages_held": nv["stages_held"], "stages": nv["stages"],
                    "cues_yes": nv["cues_yes"], "cues": nv["cues"], "arrive_check": (merged.get("checks") or {}).get("arrive"),
                    "arrival": (merged.get("measures") or {}).get("arrival"), "world_void": merged.get("world_void")},
            "old_arrive_check": arrive_old, "arrival_changes": changes, "notes": notes, "changed": old_final != nv["verdict"],
            "outcome": merged}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("record", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    rd = a.record.resolve()
    res = rescore(rd)
    out = a.out or OUT_DIR / f"{rd.parents[2].name}__{rd.parent.name}.json"
    if str(out.resolve()).startswith(str(Path("var/the colleague").resolve())) or str(out.resolve()).startswith(str(rd)):
        raise SystemExit("refusing to write into a record or the colleague's tree")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1, default=str))
    print(f"{res['task']}: old {res['old']['verdict']} -> new {res['new']['verdict']} ({res['new']['source']}: {res['new']['why']}) -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
