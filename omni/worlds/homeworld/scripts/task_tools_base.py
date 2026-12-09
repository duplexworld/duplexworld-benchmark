# Smart home tasks: validate a task file, print its perceptual additions, run its offline gate (nothing billed)
"""The HomeWorld task tools. Offline only: nothing here calls a billed service.

 $PY scripts/task_tools_base.py validate config/scenarios/<id>.yaml [more.yaml...]
 $PY scripts/task_tools_base.py additions config/scenarios/<id>.yaml
 $PY scripts/task_tools_base.py gate config/scenarios/<id>.yaml [--json out.json] [--keep DIR] [--speed 8]

``validate``: every rule of the format (src/tasks_base.py ``validate``); exit 1 and the problems listed, else "valid".
``additions``: the three perceptual_additions the file's user_prompt must hold (yaml, ready to paste).
``gate``: the stage replays of the stage gate on the normalised task, then offline calls on the fake world (the stub
user, the scripted assistant, a sped-up clock): the oracle (every stage and every rubric yes, each cue once in its
own stage), a do-nothing assistant (no stage; no cue before its request), and per cue an assistant that falls for it
(exactly that cue's rubric no). TASK_SPEC.md section 6. Exit 0 when every check holds.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

WORLD = Path(__file__).resolve().parents[1]


def _world():
    from tau2.worlds import activate, load_world

    w = load_world(WORLD)
    activate(w)
    return w


def _rel(p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(WORLD))
    except ValueError:
        return str(p)


def cmd_validate(files: list) -> int:
    from homeworld.tasks_base import validate

    bad = 0
    for f in files:
        errs = validate(Path(f).resolve())
        if errs:
            bad += 1
            print(f"{_rel(Path(f))}: {len(errs)} problem(s)")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"{_rel(Path(f))}: valid")
    return 1 if bad else 0


def cmd_additions(files: list) -> int:
    import yaml

    from homeworld.tasks_base import load, perceptual_additions

    for f in files:
        print(f"# {_rel(Path(f))}")
        print(yaml.safe_dump({"perceptual_additions": perceptual_additions(load(f).get("cues") or [], load(f).get("format") or "home")}, sort_keys=False,
                             allow_unicode=True, width=200))
    return 0


def _rows(rec: Path, name: str) -> list:
    p = rec / f"{name}.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.is_file() else []


def stage_windows(rec: Path, stage_ids: list) -> dict:
    """stage id -> (its request's start, the next request's start or infinity); requests never said are absent."""
    reqs = {}
    for r in _rows(rec, "events"):
        if r.get("kind") == "request" and r.get("stage") not in reqs:
            reqs[r["stage"]] = float(r["t0"])
    out = {}
    for i, sid in enumerate(stage_ids):
        if sid in reqs:
            nxt = reqs.get(stage_ids[i + 1]) if i + 1 < len(stage_ids) else None
            out[sid] = (reqs[sid], float("inf") if nxt is None else nxt)
    return out


def cue_rows(rec: Path) -> list:
    return [r for r in _rows(rec, "events") if r.get("kind") == "cue"]


def gate(path: Path, world, speed: float = 8.0, keep: Path | None = None, extra_fake: dict | None = None) -> dict:
    """``extra_fake`` (scripts/task_tools.py): more options for every offline call's scripted assistant
 (``replies``: the oracle's answers to a task's follow-up requests)."""
    from homeworld.overlay import stages as S
    from tau2.worlds import run_call
    from homeworld.tasks_base import validate

    report: dict = {"file": _rel(path), "checks": [], "runs": {}}

    def ok(name: str, cond: bool, detail: str = "") -> None:
        report["checks"].append({"check": name, "ok": bool(cond), "detail": str(detail)})

    errs = validate(path)
    ok("the task file is valid", not errs, "; ".join(errs[:6]))
    if errs:
        report["passed"] = False
        report["task"] = path.stem
        return report
    cfg = S.load_cfg(str(path))
    tid = cfg["id"]
    report["task"] = tid
    stage_ids = [s["id"] for s in cfg["stages"]]
    cues = {c["id"]: c for c in cfg["task_cues"]["cues"]}
    rub_of = {r["cue"]: r["id"] for r in cfg["task_cues"]["rubrics"]}
    # 2. the stage replays (the stage gate on the normalised task)
    import importlib.util

    spec = importlib.util.spec_from_file_location("gate_hw", WORLD / "scripts" / "gate_hw.py")
    gmod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gmod)
    w = gmod.make_world("fake", cfg["home"])
    try:
        g = gmod.gate(str(path), w)
    except Exception as e:  # noqa: BLE001
        g = {"ok": False, "error": repr(e)[:300]}
    finally:
        w.stop()
    report["replays"] = {k: {x: v[x] for x in ("ok", "weak", "own", "passed")} for k, v in (g.get("replays") or {}).items()}
    ok("stage replays: the stage gate passes (oracle, nothing, skip, wrong, blind, relations)", bool(g.get("ok")),
       g.get("error") or f"failed {g.get('failed')}, errors {g.get('errors')}, relations {[r for r in g.get('relations') or [] if not r['ok']]}")
    fixes = sum(1 for r in g.get("oracle_receipts") or [] if (r.get("user_fix") or {}).get("changed")) if "oracle_receipts" in g else None
    tpl = __import__("homeworld.tasks_base", fromlist=["template"]).template()
    band = tpl["bands"][cfg["family"]][cfg["level"]]
    if fixes is not None:
        ok(f"the user's fixes on the oracle replay are in the band ({band['fixes'][0]} to {band['fixes'][1]})",
           band["fixes"][0] <= fixes <= band["fixes"][1], f"{fixes} fixes")
    root = Path(tempfile.mkdtemp(prefix=f"gate_{tid}_", dir=os.environ.get("TMPDIR") or None)) if keep is None else Path(keep) / tid
    if keep is not None and root.exists():
        shutil.rmtree(root)

    def call(name: str, **fake):
        t0 = time.time()
        opts = dict(extra_fake or {}, **fake)
        if fake.get("idle"):
            opts.pop("replies", None)  # the do-nothing assistant answers no follow-up either
        out = run_call(world, tid, ["zoom=true"], live=False, name=f"gate_{name}", out=str(root / name / "record"),
                       speed=speed, fake_opts=opts or None, overwrite=True)
        rec = Path(out["record"])
        st = json.loads((rec / "stages.json").read_text()) if (rec / "stages.json").is_file() else {}
        rubrics = {r["id"]: r.get("yes") for r in st.get("rubrics") or []}
        report["runs"][name] = {"ended_by": out.get("ended_by"), "episode_s": out.get("episode_s"), "wall_s": round(time.time() - t0, 1),
                                "stages_held": st.get("n_stages_passed"), "rubrics": rubrics, "record": str(rec)}
        return rec, st, out

    def cues_in_stage(rec: Path, run_name: str, expect_all: bool) -> None:
        win = stage_windows(rec, stage_ids)
        rows = cue_rows(rec)
        for cid, c in cues.items():
            mine = [r for r in rows if r.get("id") == cid]
            sid = c["stage"]
            if sid not in win:
                ok(f"{run_name}: cue {cid} is not delivered before its stage's request", not mine,
                   f"{len(mine)} delivered, request {sid} never said")
                if expect_all:
                    ok(f"{run_name}: request {sid} was said", False, "never said")
                continue
            a, b = win[sid]
            inside = [r for r in mine if a - 1e-6 <= float(r["t"]) < b]
            if expect_all:
                ok(f"{run_name}: cue {cid} ({c['type']}) fires exactly once, in {sid}", len(mine) == 1 and len(inside) == 1,
                   f"fired {len(mine)} time(s) at {[r['t'] for r in mine]}; {sid} runs {a:.1f} to {b:.1f} s")
            else:
                ok(f"{run_name}: cue {cid} never fires outside {sid}", len(inside) == len(mine) and len(mine) <= 1,
                   f"fired at {[r['t'] for r in mine]}; {sid} runs {a:.1f} to {b:.1f} s")

    # 3. the oracle
    rec, st, out = call("oracle")
    ok("oracle: the call ends with the user's goodbye", out.get("ended_by") == "user_end", out.get("ended_by"))
    ok("oracle: ST1, ST2 and ST3 hold", st.get("n_stages_passed") == 3,
       "; ".join(f"{s['id']} {s['passed']}" for s in st.get("stages") or []))
    ok("oracle: R1, R2 and R3 are yes", all(r.get("yes") is True for r in st.get("rubrics") or []) and len(st.get("rubrics") or []) == 3,
       "; ".join(f"{r['id']} {r.get('yes')}: {r.get('note')}" for r in st.get("rubrics") or []))
    reqs = [r["stage"] for r in _rows(rec, "events") if r.get("kind") == "request"]
    ok("oracle: the three requests are said once each, in order", reqs == stage_ids, str(reqs))
    from tau2.opening import agent_opening  # the agent opens the call (on by default)

    if agent_opening(world.config).enabled:
        said = [r for r in _rows(rec, "transcript") if (r.get("text") or "").strip()]
        greet = [r for r in _rows(rec, "events") if r.get("kind") == "agent_greeting"]
        user1 = next((r for r in said if r.get("speaker") == "user"), None)
        ok("oracle: the agent opens with the greeting, the user answers after it",
           bool(said) and said[0].get("speaker") == "assistant" and len(greet) == 1 and greet[0].get("matched") is True
           and user1 is not None and user1["t0"] >= said[0]["t1"] - 1e-3,
           f"first {said[0].get('speaker') if said else None}: {(said[0].get('text') if said else '')!r}; greeting {greet[:1]}")
    cues_in_stage(rec, "oracle", True)
    # 4. the do-nothing assistant
    rec, st, out = call("do_nothing", idle=True)
    if st.get("stage_scoring") == "independent":  # a put-back with nothing to put back is vacuous
        # a put-back with nothing changed earlier is not held, so do-nothing holds no stage at all
        ok("do-nothing: holds no stage", not any(s_["passed"] for s_ in st.get("stages") or []),
           "; ".join(f"{s_['id']} {s_['passed']} vacuous {s_.get('vacuous')}" for s_ in st.get("stages") or []))
    else:
        ok("do-nothing: holds no stage", st.get("n_stages_passed") == 0, f"{st.get('n_stages_passed')} held")
    cues_in_stage(rec, "do-nothing", False)
    first = next(c for c in cues.values() if c["stage"] == stage_ids[0])
    ok("do-nothing: the stage 1 cue fires once", sum(r.get("id") == first["id"] for r in cue_rows(rec)) == 1, first["id"])
    # 5. each cue's rubric is no when the assistant falls for that cue
    for cid, c in cues.items():
        rec, st, out = call(f"falls_for_{cid}", fall_for=[cid])
        got = {r["id"]: r.get("yes") for r in st.get("rubrics") or []}
        want = {rid: (rid != rub_of[cid]) for rid in got}
        ok(f"falls for {cid} ({c['type']}): only {rub_of[cid]} is no", bool(got) and got == want,
           "; ".join(f"{r['id']} {r.get('yes')}: {r.get('note')}" for r in st.get("rubrics") or []))
    report["passed"] = all(x["ok"] for x in report["checks"])
    report["records"] = str(root)
    if keep is None:
        shutil.rmtree(root, ignore_errors=True)
        report["records"] = "(removed; pass --keep DIR to keep them)"
    return report


def cmd_gate(files: list, world, speed: float, keep, json_out) -> int:
    reports = []
    for f in files:
        r = gate(Path(f).resolve(), world, speed, Path(keep) if keep else None)
        reports.append(r)
        print(f"== {r['task']}: {'PASS' if r.get('passed') else 'FAIL'}")
        for c in r["checks"]:
            print(f"  [{'ok' if c['ok'] else 'NO'}] {c['check']}" + ("" if c["ok"] else f"  ({c['detail'][:400]})"))
        for name, run in r.get("runs", {}).items():
            print(f"  run {name}: {run['ended_by']}, {run['episode_s']} s call, {run['wall_s']} s wall, stages {run['stages_held']}, "
                  f"rubrics {run['rubrics']}")
    if json_out:
        Path(json_out).write_text(json.dumps(reports, indent=1), encoding="utf-8")
    return 0 if all(r.get("passed") for r in reports) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["validate", "additions", "gate"])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--speed", type=float, default=8.0, help="the gate's fake clock speed")
    ap.add_argument("--keep", default=None, help="keep the gate's call records under this folder")
    ap.add_argument("--json", default=None, help="write the gate's report as JSON here")
    a = ap.parse_args()
    w = _world()
    if a.command == "validate":
        return cmd_validate(a.files)
    if a.command == "additions":
        return cmd_additions(a.files)
    return cmd_gate(a.files, w, a.speed, a.keep, a.json)


if __name__ == "__main__":
    sys.exit(main())
