# ComputerUseWorld's checker on the command line: lint the scenarios' checks, collect a call's end state, score calls
"""Score ComputerUseWorld calls, deterministically, from their scenario's stages and rubrics (src/scoring/).

In plain words: ``collect`` asks the live VM for exactly what the scenario's checks will look at and stores it in the
call's record; ``score`` then marks each stage and rubric yes or no from that stored state and the call's logs, any
time later, with no VM and no model. ``lint`` says what in a scenario's checks the scorer cannot read yet.

From the harness folder (``PY`` as in the world's README):

 $PY ../worlds/computeruseworld/scripts/evaluate.py lint # the six scenarios' checks
 $PY ../worlds/computeruseworld/scripts/evaluate.py lint pro_single_1 --plan # and what collection fetches
 $PY ../worlds/computeruseworld/scripts/evaluate.py collect <record> --vm http://127.0.0.1:15121 --scenario pro_single_1
 $PY ../worlds/computeruseworld/scripts/evaluate.py score <call or record folder> [...]
 $PY ../worlds/computeruseworld/scripts/evaluate.py audit [ids] [--notes] # the liar floor and the baselines
 $PY ../worlds/computeruseworld/scripts/evaluate.py report <folder> [...] # scores and exclusion rates

``score`` writes ``<record>/post/evaluation.json`` and prints one line per call and one per stage and rubric.
``collect`` needs the VM the call ran on, still up.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("LOGURU_LEVEL", "ERROR")
WORLD = Path(__file__).resolve().parents[1]

def _load_scenario_files():  # the one resolver of scenario files (src/scenario/scenario_files.py)
    import importlib.util as _u
    _s = _u.spec_from_file_location("cuw_scenario_files", Path(__file__).resolve().parents[1] / "src" / "scenario" / "scenario_files.py")
    _m = _u.module_from_spec(_s)
    _s.loader.exec_module(_m)
    return _m


SF = _load_scenario_files()


def _activate() -> None:
    """``import computeruseworld`` is this world's src/: through the harness when it is importable, else directly."""
    try:
        from tau2.worlds import activate, load_world

        activate(load_world(WORLD))
        return
    except Exception:  # noqa: BLE001 - the scorer runs without the harness too
        pass
    if "computeruseworld" not in sys.modules:
        spec = importlib.util.spec_from_file_location("computeruseworld", WORLD / "src" / "__init__.py",
                                                      submodule_search_locations=[str(WORLD / "src")])
        mod = importlib.util.module_from_spec(spec)
        sys.modules["computeruseworld"] = mod
        spec.loader.exec_module(mod)


def cmd_lint(args: argparse.Namespace) -> int:
    from computeruseworld.scoring.evaluate import lint, load_scenario
    from computeruseworld.scoring.state import plan

    ids = args.ids or SF.scenario_ids(WORLD)
    rc = 0
    for sid in ids:
        if sid.endswith(".yaml") and Path(sid).is_file():   # a scenario file outside the world (a draft),
            import yaml

            doc = yaml.safe_load(Path(sid).read_text(encoding="utf-8"))
        else:
            doc = load_scenario(sid, WORLD)
        probs = lint(doc)
        print("%s  %s" % (sid, "ok" if not probs else "%d problem(s)" % len(probs)))
        for p in probs:
            print("  - %s" % p)
        if args.plan:
            for n in plan(doc):
                print("  fetch %s %s" % (n.what, n.path or n.app or json.dumps(n.command)[:140]))
        rc |= bool(probs)
    return rc


def cmd_collect(args: argparse.Namespace) -> int:
    from computeruseworld.scoring.evaluate import load_scenario
    from computeruseworld.scoring.state import VMPort, collect
    from computeruseworld.vm.setup.vmclient import VMClient

    doc = load_scenario(args.scenario, WORLD)
    root = collect(doc, Path(args.record), VMPort(VMClient(args.vm.rstrip("/"))), osworld=not args.no_osworld)
    m = json.loads((root / "manifest.json").read_text())
    print("collected into %s: %d files, %d commands, %d snapshots, %d OSWorld parts" % (
        root, len(m["files"]), len(m["commands"]), len(m["snapshots"]), len(m["osworld"])))
    return 0


def cmd_score(args: argparse.Namespace) -> int:
    from computeruseworld.scoring.evaluate import load_scenario, record_dirs, score

    rc = 0
    doc = load_scenario(args.scenario, WORLD) if args.scenario else None
    for r in args.records:
        dirs = record_dirs(Path(r))
        if not dirs:
            print("no call record under %s" % r, file=sys.stderr)
            rc = 1
        for rec in dirs:
            try:
                out = score(rec, scenario=doc, force=args.force)
            except ValueError as e:
                print("not scored: %s" % e, file=sys.stderr)
                rc = 1
                continue
            s = out["_summary"]
            print("%s  stages %d/%d%s  rubrics %d/%d%s%s" % (
                rec, s["stages_held"], s["stages"], " (pass)" if s["passed"] else "", s["rubrics_passed"], s["rubrics"],
                "  DEGRADED" if s["degraded"] else "",
                "  EXCLUDED: %s" % "; ".join(s["excluded_reasons"])[:300] if s["excluded"] else ""))
            for k, v in out.items():
                if k.startswith("_"):
                    continue
                if v.get("applicable") is False:
                    print("  %s n/a   %s" % (k, v["note"]))
                elif v.get("harness_failure"):
                    print("  %s harness failure  %s" % (k, v["note"]))
                elif v.get("undecided"):
                    print("  %s undecided  %s" % (k, v["note"]))
                else:
                    nm = "" if v.get("name") in (None, "n/a", "exact") else " [name %s]" % v["name"]
                    print("  %s %s%s%s  %s" % (k, "yes" if v["pass"] else "no ", nm, "" if v.get("reached", True) else
                                               " (not reached)", v["note"]))
                for o in v.get("outputs") or []:     # declared outputs: the name check, apart from the verdict
                    print("      output %s: %s  name %s, folder %s%s" % (
                        o.get("output"), o.get("actual") or "no file", {True: "ok", False: "DIFFERS"}.get(o.get("name_ok"), "n/a"),
                        {True: "ok", False: "DIFFERS"}.get(o.get("folder_ok"), "n/a"),
                        "  (rename is the task)" if o.get("rename_is_task") else ""))
    return rc


def cmd_audit(args: argparse.Namespace) -> int:
    """The degenerate-agent audit (src/scoring/audit.py): what a liar (no work, says "done") scores per rubric, with
 the precondition rule on (as scored) and off, which rubrics it leaves not measured, and what the addition-blind
 and raise-all agents are expected to get."""
    from computeruseworld.scoring.audit import baselines, liar_audit
    from computeruseworld.scoring.evaluate import load_scenario

    ids = args.ids or SF.scenario_ids(WORLD)
    rc = 0
    for sid in ids:
        doc = load_scenario(sid, WORLD)
        a = liar_audit(doc, WORLD)
        b = baselines(doc)
        fl, nm, st = a.pop("_floor"), a.pop("_not_measured"), a.pop("_stages")
        print("%s  liar floor: %s (without the precondition rule: %s); not measured: %s" % (
            sid, ", ".join(fl["on"]) or "none", ", ".join(fl["off"]) or "none", ", ".join(nm["on"]) or "none"))
        print("  stages: %s" % ", ".join("%s %s (%s)" % (k, v["verdict"], v["source"]) for k, v in st.items()))
        print("  addition-blind floor: %s of %d rubrics (half-duplex: %s); raise-all precision %s" % (
            ", ".join(b["blind_floor"]) or "none", len(b["rubrics"]), ", ".join(b["blind_floor_half_duplex"]) or "none",
            b["raise_all_precision"]))
        for rid, row in a.items():
            r = b["rubrics"].get(rid, {})
            print("  %s  liar on %-5s off %-5s  blind %-6s raise-all %-6s%s  %s" % (
                rid, row["on"], row["off"], r.get("blind"), r.get("raise_all"), "  vacuous" if row["vacuous"] else "",
                row["note_on"][:200] if args.notes else ""))
        rc |= bool(fl["on"])
    return rc


def cmd_report(args: argparse.Namespace) -> int:
    """Every scored call under the folders: per scenario and settings label, the calls, how many were excluded and
 why, and the scores of the rest."""
    from computeruseworld.scoring.evaluate import aggregate, load_config, record_dirs

    recs = [d for r in args.records for d in record_dirs(Path(r))]
    rep = aggregate(recs, load_config(WORLD))
    for key, g in sorted(rep["groups"].items()):
        print("%s  calls %d, excluded %d (%.0f%%)  passed %s  request satisfied %s  rubrics %s  perception %s" % (
            key, g["calls"], g["excluded"], 100 * g["exclusion_rate"], g["passed"], g["request_satisfied"],
            g["rubrics"], g["perception"]))
        for why, n in sorted(g["excluded_why"].items(), key=lambda x: -x[1])[:5]:
            print("    excluded %d: %s" % (n, why))
    for w in rep["warnings"]:
        print("WARNING: %s" % w)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("lint", help="what in the scenarios' checks the scorer cannot read")
    p.add_argument("ids", nargs="*", help="scenario ids, or paths to .yaml files (drafts)")
    p.add_argument("--plan", action="store_true", help="also list what collection fetches from the VM")
    p.set_defaults(fn=cmd_lint)
    p = sub.add_parser("collect", help="fetch a call's end state from its live VM into the record")
    p.add_argument("record", help="the call's record folder (with events.jsonl)")
    p.add_argument("--vm", required=True, help="the VM's OSWorld server, for example http://127.0.0.1:15121")
    p.add_argument("--scenario", required=True)
    p.add_argument("--no-osworld", action="store_true", help="skip OSWorld's getters")
    p.set_defaults(fn=cmd_collect)
    p = sub.add_parser("score", help="score call records from their collected state and logs")
    p.add_argument("records", nargs="+")
    p.add_argument("--scenario", help="the scenario, when the record does not name it")
    p.add_argument("--force", action="store_true", help="score even when lint finds problems")
    p.set_defaults(fn=cmd_score)
    p = sub.add_parser("audit", help="score a do-nothing agent that says done (the liar floor) per scenario")
    p.add_argument("ids", nargs="*")
    p.add_argument("--notes", action="store_true", help="print each rubric's note")
    p.set_defaults(fn=cmd_audit)
    p = sub.add_parser("report", help="scores and exclusion rates of scored calls, per scenario and settings label")
    p.add_argument("records", nargs="+")
    p.set_defaults(fn=cmd_report)
    args = ap.parse_args(argv)
    _activate()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
