#!/usr/bin/env python3
# export the VM dispatcher's op table and the tool-to-op map to data/apps/op_table.json ()
"""Write data/apps/op_table.json: every op the VM-side dispatcher registers (src/vm/app_ops/core.py plus each app
module), which tool runs which op, and the problems between the two (a tool without its op, an argument mismatch,
an app without locate or snapshot). The harness bridge reads it; ``core.ping`` in the VM reports the same
``table_sha256``, so the bridge can tell when the VM runs an older upload.

 $PY ../worlds/computeruseworld/scripts/export_op_table.py # write it
 $PY ../worlds/computeruseworld/scripts/export_op_table.py --check # exit 1 if the file is stale
 $PY ../worlds/computeruseworld/scripts/export_op_table.py --strict # exit 1 on any problem too

The output has no timestamp, so it changes only when the ops or the tools change.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("LOGURU_LEVEL", "ERROR")
WORLD = Path(__file__).resolve().parents[1]
OUT = WORLD / "data" / "apps" / "op_table.json"
FORMAT = "cuw-op-table/1"


def load_core(root: Path):
    """The dispatcher with every app module loaded, imported the way the VM imports it (a package)."""
    vm = str(root / "src" / "vm")
    if vm not in sys.path:
        sys.path.insert(0, vm)
    core = importlib.import_module("app_ops.core")
    core.load_apps()
    return core


def build(root: Path = WORLD) -> dict:
    from tau2.worlds import activate, load_world

    activate(load_world(WORLD))
    from computeruseworld.apps import registry as reg

    core = load_core(root)
    d = core.DEFAULT
    table = d.table()
    by_app: dict = {}
    apps = reg.load_apps(root)
    for app_id, app in apps.items():
        rows = [r["name"] for r in table if r["app"] == app_id]
        by_app[app_id] = {"backend": app.backend, "backend_loaded": app.backend not in d.load_errors and (
            root / "src" / "vm" / "app_ops" / f"{app.backend}.py").is_file(), "ops": rows,
            "missing_required": d.missing_required().get(app_id, list(core.REQUIRED_PER_APP) if not rows else [])}
    tools: dict = {}
    files = [(reg._rel(f, root), None, f) for f in reg.world_tool_files(reg.max_settings(root), root)]
    files += [(a.tools, a.id, a.tools_path(root)) for a in apps.values() if a.tools_path(root).is_file()]
    problems: list[str] = []
    for rel, app, path in files:
        try:
            got, _ = reg.read_tools(path, root, app)
        except reg.RegistryError as e:
            problems.append(str(e))
            continue
        for t in got:
            op_name = reg.tool_op(t["name"], root)
            row = d.ops.get(op_name) if op_name else None
            tools[t["name"]] = {"file": rel, "app": app or "world", "op": op_name,
                                "runs_on": "host" if op_name is None else "vm",
                                "class": row.cls if row else None, "background": t["background"],
                                "args": sorted(t["parameters"]["properties"])}
    out = {"format": FORMAT, "version": core.VERSION, "protocol": core.PROTOCOL, "table_sha256": d.table_sha256(),
           "vm": {"root": core.VM_ROOT, "package": core.VM_PACKAGE, "lock_path": core.LOCK_PATH,
                  "job_dir": core.JOB_DIR, "run_python_kill_s": core.RUN_PYTHON_KILL_S,
                  "op_budget_s": core.OP_BUDGET_S},
           "error_codes": core.ERROR_CODES, "ops": table, "apps": by_app, "tools": tools,
           "host_tools": sorted(reg.HOST_TOOLS), "load_errors": dict(sorted(d.load_errors.items()))}
    problems += reg.check_op_table(out, root)
    for name, err in sorted(d.load_errors.items()):
        problems.append(f"app module {name} failed to load: {err}")
    out["problems"] = sorted(set(problems))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Export the VM op table to data/apps/op_table.json.")
    ap.add_argument("--check", action="store_true", help="do not write; exit 1 when the file on disk is stale")
    ap.add_argument("--strict", action="store_true", help="exit 1 when there is any problem")
    ap.add_argument("--out", default=str(OUT), help="where to write (default data/apps/op_table.json)")
    args = ap.parse_args(argv)
    table = build()
    text = json.dumps(table, indent=1, sort_keys=False, ensure_ascii=True) + "\n"
    out = Path(args.out)
    if args.check:
        same = out.is_file() and out.read_text(encoding="utf-8") == text
        print(f"{out}: {'up to date' if same else 'stale: run export_op_table.py'}")
        rc = 0 if same else 1
    else:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}: {len(table['ops'])} ops, {len(table['tools'])} tools, sha256 {table['table_sha256'][:12]}")
        rc = 0
    for p in table["problems"]:
        print(f"  problem: {p}")
    if args.strict and table["problems"]:
        rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
