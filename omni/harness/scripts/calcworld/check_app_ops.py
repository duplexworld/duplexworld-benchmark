# preflight for a world's own VM-side ops (desktop.app_ops): does the package answer what its op table says?
"""Check, before any call, that a world's op table and its VM package agree (``tau2.desktop.app_ops``).

Plain version: a world that brings its own VM actions hands the harness two things, a list of actions (the op
table, a JSON file the world exports from its package) and the package itself. If someone edits the package and
forgets to export the table again, the VM would refuse the call at its first ping. This script finds that on the
host in a second: it runs the package the way the VM runs it (a fresh python, the compiled ``/run_python`` code)
and compares the answer with the table. With ``--vm`` it also asks a running VM the same question.

 python scripts/calcworld/check_app_ops.py --world computeruseworld
 python scripts/calcworld/check_app_ops.py --world computeruseworld --op-table data/apps/op_table.json \\
 --package-dir src/vm/app_ops # when world.yaml does not name desktop.app_ops yet
 python scripts/calcworld/check_app_ops.py --world computeruseworld --vm http://127.0.0.1:15129

Prints one JSON line: ``ok``, the table's version and hash, ``local`` (what the package answered on the host, and
which ops differ from the table: added, removed, changed), ``vm`` when asked, and ``problems``. Exit 0 when the
table, the package and the VM agree, 1 when they do not, 2 on a usage error. No model call, no VM unless ``--vm``.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Optional

os.environ.setdefault("LOGURU_LEVEL", "ERROR")

# The package's own overrides of its VM-wide lock and job folder (ComputerUseWorld core.py), pointed into a
# temporary folder on the host so the check never touches /tmp/cuw_app_ops.lock. Harmless for any other package.
LOCAL_ENV = {"CUW_OPS_LOCK": "{tmp}/ops.lock", "CUW_JOB_DIR": "{tmp}/jobs"}
HASH_KEYS = ("name", "class", "args", "optional", "internal", "long_running")


def spec_of(world: Any, op_table: Optional[str], package_dir: Optional[str], python: Optional[str]) -> dict:
    """``desktop.app_ops`` of the world, with the command-line paths over it."""
    spec = dict((world.section("desktop") or {}).get("app_ops") or {})
    if op_table:
        spec["op_table"] = op_table
    if package_dir:
        spec["package_dir"] = package_dir
    if python:
        spec["python"] = python
    return spec


def row_diff(table_rows: list[Mapping[str, Any]], package_rows: list[Mapping[str, Any]]) -> dict[str, list[str]]:
    """Op names the package has and the table lacks (added), the reverse (removed), and those whose class,
 arguments or flags differ (changed)."""
    t = {r["name"]: {k: r.get(k) for k in HASH_KEYS} for r in table_rows}
    p = {r["name"]: {k: r.get(k) for k in HASH_KEYS} for r in package_rows}
    return {"added": sorted(set(p) - set(t)), "removed": sorted(set(t) - set(p)),
            "changed": sorted(n for n in set(t) & set(p) if t[n] != p[n])}


def run_local(w: Any, python: str, timeout_s: float = 60.0) -> dict[str, Any]:
    """Run ``core.ping`` and ``core.ops`` of a copy of the package laid out as in the VM, by a fresh ``python``."""
    from tau2.domains.calc.vm.client import parse_run_python_reply, world_reply

    out: dict[str, Any] = {"python": python}
    with tempfile.TemporaryDirectory(prefix="app_ops_check_") as tmp:
        dst = Path(tmp) / "vm" / w.package
        dst.mkdir(parents=True)
        for f in w.upload_files():
            shutil.copy2(f["local_path"], dst / os.path.basename(f["path"]))
        local = dataclasses.replace(w, vm_root=str(Path(tmp) / "vm"))
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp, **{k: v.format(tmp=tmp) for k, v in LOCAL_ENV.items()}}

        def call(op: str) -> Any:
            code = local.run_python_code(local.request(op, {}, 3.0))
            try:
                p = subprocess.run([python, "-c", code], capture_output=True, text=True, env=env, cwd=tmp,
                                   timeout=timeout_s)
            except subprocess.TimeoutExpired:
                return None
            return world_reply(parse_run_python_reply(200, {"return_code": p.returncode, "output": p.stdout,
                                                            "error": p.stderr}, t_req=0.0, t_resp=0.0, op=op))

        ping = call(w.ping_op)
        if ping is None or not ping.ok:
            why = f"no answer in {timeout_s:.0f} s" if ping is None else (ping.error or ping.stderr_tail)
            out["problems"] = [f"the package did not answer {w.ping_op} on the host: {why}"]
            return out
        out["problems"] = w.ping_problems(ping.payload)
        got = ping.payload.get("receipt") or {}
        out.update(version=got.get("version"), protocol=got.get("protocol"), table_sha256=got.get("table_sha256"))
        ops = call("core.ops") if w.op_class("core.ops") == "read" else None
        if ops is not None and ops.ok and isinstance(ops.payload, dict):
            rows = list((ops.payload.get("receipt") or {}).get("ops") or [])
            table = json.loads(Path(w.op_table_path).read_text(encoding="utf-8"))
            out["diff"] = row_diff(table.get("ops") or [], rows)
    return out


def run_vm(w: Any, url: str, timeout_s: float = 40.0) -> dict[str, Any]:
    """``core.ping`` through the VM's ``/run_python``, with the harness's own compiled code and reply parser."""
    import requests

    from tau2.domains.calc.vm.client import parse_run_python_reply, world_reply

    code = w.run_python_code(w.request(w.ping_op, {}, 3.0))
    try:
        r = requests.post(url.rstrip("/") + "/run_python", json={"code": code}, timeout=timeout_s)
        body = r.json()
    except (requests.RequestException, ValueError) as e:
        return {"url": url, "problems": [f"no answer from {url}/run_python: {type(e).__name__}: {e}"]}
    res = world_reply(parse_run_python_reply(r.status_code, body, t_req=0.0, t_resp=0.0, op=w.ping_op))
    if not res.ok:
        return {"url": url, "problems": [f"{w.ping_op} failed in the VM: {res.error_code}: {res.error}"]}
    got = res.payload.get("receipt") or {}
    return {"url": url, "version": got.get("version"), "table_sha256": got.get("table_sha256"),
            "healed": res.payload.get("healed"), "problems": w.ping_problems(res.payload)}


def check(world_ref: str, *, op_table: Optional[str] = None, package_dir: Optional[str] = None,
          python: Optional[str] = None, local_python: Optional[str] = None, vm: Optional[str] = None) -> dict[str, Any]:
    """The report ``main`` prints. Raises ``WorldError`` when the world or its app_ops cannot be found."""
    from tau2.desktop.app_ops import AppOpsError, load_world_ops
    from tau2.worlds import WorldError, find_world

    world = find_world(world_ref)
    spec = spec_of(world, op_table, package_dir, python)
    if not spec:
        raise WorldError(f"{world.name}: world.yaml names no desktop.app_ops; pass --op-table and --package-dir")
    report: dict[str, Any] = {"world": world.name, "spec": spec}
    try:
        w = load_world_ops(world.root, spec)
    except AppOpsError as e:
        report.update(ok=False, problems=[f"the op table or package does not load: {e}"])
        return report
    report.update(version=w.version, protocol=w.protocol, table_sha256=w.table_sha256, op_table=w.op_table_path,
                  ops=len(w.ops), tools=len(w.tools), package_files=len(w.package_files))
    py = local_python or ("/usr/bin/python3" if Path("/usr/bin/python3").is_file() else sys.executable)
    report["local"] = run_local(w, py)
    problems = [f"host: {p}" for p in report["local"].get("problems", [])]
    if vm:
        report["vm"] = run_vm(w, vm)
        problems += [f"vm: {p}" for p in report["vm"].get("problems", [])]
    report.update(ok=not problems, problems=problems)
    return report


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--world", required=True, help="a world name in the worlds folder, or a world folder")
    ap.add_argument("--op-table", help="the op table, relative to the world folder (over world.yaml)")
    ap.add_argument("--package-dir", help="the package folder, relative to the world folder (over world.yaml)")
    ap.add_argument("--python", help="the VM's python for the command-line form (over world.yaml)")
    ap.add_argument("--local-python", help="the host python that runs the package (default /usr/bin/python3)")
    ap.add_argument("--vm", help="also ping a running VM's OSWorld server, for example http://127.0.0.1:15129")
    args = ap.parse_args(argv)
    from tau2.worlds import WorldError

    try:
        report = check(args.world, op_table=args.op_table, package_dir=args.package_dir, python=args.python,
                       local_python=args.local_python, vm=args.vm)
    except WorldError as e:
        print(json.dumps({"ok": False, "problems": [str(e)]}, sort_keys=True))
        return 2
    print(json.dumps(report, sort_keys=True, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
