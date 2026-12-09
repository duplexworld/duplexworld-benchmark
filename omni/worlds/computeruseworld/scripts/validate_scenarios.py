#!/usr/bin/env python3
# validate ComputerUseWorld scenario files (one, several or all) and print clear messages
"""Validate config/scenarios/<id>.yaml against the contract (docs/CONTRACT.md sections 7 and 8).

Run from the harness folder with the harness's Python (the tools validator is the harness's):

 $PY ../worlds/computeruseworld/scripts/validate_scenarios.py # every scenario file
 $PY ../worlds/computeruseworld/scripts/validate_scenarios.py pro_multi_1 # by id (or a path to a.yaml)
 $PY ../worlds/computeruseworld/scripts/validate_scenarios.py --quiet # errors only
 $PY ../worlds/computeruseworld/scripts/validate_scenarios.py --json # one JSON object
 $PY ../worlds/computeruseworld/scripts/validate_scenarios.py ide_single_1 --sha # each start file's sha256
 $PY ../worlds/computeruseworld/scripts/validate_scenarios.py --drafts # draft files kept outside the world, one by one
 $PY ../worlds/computeruseworld/scripts/validate_scenarios.py --drafts <folder of draft yaml files>

The files in config/scenarios are also checked together: the probe's six (one per cell, ids <cell>_1, numbers 1 to
6) beside the extras world.yaml lists (defaults.scenario.extras, numbers 7 to 12), unique numbers, and over the six:
at least six of the nine addition rows and none scored by more than three rubrics except a row with its own cap (the
S1 distractor). The extras' rows are shown as a note beside the probe's, never capped. "ok" means no error: the
scorer's lint and the user simulator's check accepted the file, and a check that cannot run is an error.
Drafts (--drafts) are checked one by one: any <cell>_<n>, no number rule, nothing across files; their data folders
<id>/ are found under --data, else the world's data/scenarios/, else next to the draft file.

Exit 0 when there is no error (with --strict, no warning either), 1 otherwise, 2 for a bad command line.
Nothing is billed and nothing leaves the machine: it reads the world's files only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("LOGURU_LEVEL", "ERROR")  # the harness logs its registry at import; not wanted here
WORLD = Path(__file__).resolve().parents[1]


def _activate():
    from tau2.worlds import activate, load_world

    activate(load_world(WORLD))


def _shas(root: Path, rep, data=None) -> list[str]:
    from computeruseworld.scenario.validate import data_root_for, sha256_of, source_path

    start = rep.doc.get("start") if isinstance(rep.doc, dict) else None
    files = start.get("files") if isinstance(start, dict) else None
    base = data_root_for(root, rep.id, rep.path, data)
    out = []
    for i, f in enumerate(files if isinstance(files, list) else []):
        if isinstance(f, dict) and isinstance(f.get("src"), str):
            src = source_path(root, rep.id, f["src"], base)
            out.append(f"start.files[{i}] {f['src']} " + (sha256_of(src) if src.is_file() else "(missing)"))
    mail = start.get("mail") if isinstance(start, dict) else None
    if isinstance(mail, dict) and isinstance(mail.get("seed"), str):
        seed = source_path(root, rep.id, mail["seed"], base)
        out.append(f"start.mail {mail['seed']} " + (sha256_of(seed) if seed.is_file() else "(missing)"))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Validate ComputerUseWorld scenario files.")
    ap.add_argument("scenarios", nargs="*", help="scenario ids or .yaml paths (default: all)")
    ap.add_argument("--root", default=str(WORLD), help="the world folder (default: this world)")
    ap.add_argument("--quiet", action="store_true", help="print errors only (no warnings, no notes)")
    ap.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    ap.add_argument("--strict", action="store_true", help="a warning also fails")
    ap.add_argument("--sha", action="store_true",
                    help="also print each start file's actual sha256, to pin it in the scenario file")
    ap.add_argument("--drafts", action="store_true",
                    help="the files are drafts kept outside the world: no numbering rule, no rules across files "
                         "(default files: every .yaml under the drafts folder)")
    ap.add_argument("--data", default=None, help="the folder holding each scenario's <id>/ data (default: see above)")
    args = ap.parse_args(argv)

    _activate()
    from computeruseworld.apps.registry import RegistryError
    from computeruseworld.scenario.validate import validate_world

    try:
        result = validate_world(Path(args.root), args.scenarios or None, drafts=args.drafts, data_root=args.data)
    except RegistryError as e:
        print(f"the world's registry is broken: {e}", file=sys.stderr)
        return 1
    reports, cells = result.reports, result.world_problems
    n_err = sum(len(r.errors) for r in reports) + sum(p.level == "error" for p in cells)
    n_warn = sum(len(r.warnings) for r in reports) + sum(p.level == "warning" for p in cells)
    failed = n_err > 0 or (args.strict and n_warn > 0)

    if args.json:
        print(json.dumps({
            "ok": not failed, "errors": n_err, "warnings": n_warn,
            "scenarios": [{"id": r.id, "path": str(r.path), "ok": r.ok, "tool_count": r.tool_count,
                           "tools_complete": r.tools_complete, "tool_sources": r.tool_sources,
                           "problems": [vars(p) for p in r.problems]} for r in reports],
            "world": [vars(p) for p in cells]}, indent=1))
        return 1 if failed else 0

    if not reports:
        print("no draft files found" if args.drafts else
              f"no scenario files in {Path(args.root) / 'config' / 'scenarios'}")
    for r in reports:
        tools = "tools ?" if r.tool_count is None else (
            f"tools {r.tool_count}" + ("" if r.tools_complete else " (incomplete: an app has no tools file yet)"))
        head = "ok  " if r.ok else "FAIL"
        print(f"{head} {r.id:<16} {tools}; {len(r.errors)} errors, {len(r.warnings)} warnings")
        for p in r.problems:
            if p.level == "error" or not args.quiet:
                print(f"     {p}")
        if args.sha:
            for line in _shas(Path(args.root), r, args.data):
                print(f"     sha256: {line}")
    shown = [p for p in cells if p.level == "error" or not args.quiet]
    if shown:
        print("across the scenarios:")
        for p in shown:
            print(f"     {p}")
    ok = sum(1 for r in reports if r.ok)
    print(f"{len(reports)} files, {ok} ok, {len(reports) - ok} failed; {n_err} errors, {n_warn} warnings")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
