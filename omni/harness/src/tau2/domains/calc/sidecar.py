# load a seed's OSWorld sidecar with absolute paths and verified sha pins (C-8, C-23)
"""Load the OSWorld sidecar of a desktop-VM world's seed with every local path made ABSOLUTE and every pin
verified (RV2 issue 5). OSWorld's SetupController resolves ``upload_file`` ``local_path`` and the
``local_file`` getter resolves ``evaluator.expected.path`` against the process CWD; the sidecars hold paths
relative to the world's folder, so they are rewritten at load.

 from tau2.domains.calc.sidecar import load_sidecar
 sc = load_sidecar("s0") # the active call's world; or a sidecar path
 DesktopEnv.reset(task_config=sc)... # now CWD-independent (through the OSWorld shim, C-36)

 python -m tau2.domains.calc.sidecar --world calcworld s0 [--full] # CLI: verify and print

A seed's sidecar is ``<scenario_data>/<scenario>/sidecar.json`` of the scenario that holds the seed's files.
Checks (``SidecarError`` lists every problem): files exist; sha256 of the input, gold, calc_ops.py and notify.py
equal the pins of the sidecar's ``calcworld`` block; every plain value that block copies from the seed table
equals the table (the seed table is the only one, brief R-1).

A world with its own VM-side ops (``desktop.app_ops``) pins its package instead of calc_ops.py: the
``calcworld.app_ops`` block (``WorldOps.sidecar_block``) must name the op table's ``table_sha256`` and every
package file with its sha256, equal to the package the call loaded.
"""

import argparse
import copy
import hashlib
import json
import os
import sys
from typing import TYPE_CHECKING, Any, Optional, Union

from tau2.domains.calc.errors import SidecarError

if TYPE_CHECKING:
    from tau2.desktop.call import DesktopCall

__all__ = [
    "SidecarError",
    "load_sidecar",
    "sidecar_path",
    "main",
]

PathLike = Union[str, "os.PathLike[str]"]


def _call(call: Optional["DesktopCall"]) -> "DesktopCall":
    if call is not None:
        return call
    from tau2.desktop.call import active_call

    return active_call()


def sidecar_path(seed_or_path: PathLike, call: Optional["DesktopCall"] = None) -> str:
    """Absolute path of the sidecar for a seed id, or of an existing sidecar file given by path."""
    seed_or_path = os.fspath(seed_or_path)
    if os.path.exists(seed_or_path):
        return os.path.abspath(seed_or_path)
    return str(_call(call).seed_data_dir(seed_or_path) / "sidecar.json")


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _abs(p: str, root: str) -> str:
    return p if os.path.isabs(p) else os.path.normpath(os.path.join(root, p))


def _load_json(path: str) -> Any:
    with open(path) as f:
        return json.load(f)


def load_sidecar(
    seed_or_path: PathLike, call: Optional["DesktopCall"] = None, verify: bool = True
) -> dict[str, Any]:
    """Load the sidecar, make every local path absolute, and verify pins and seed fields.

 Returns a deep copy with ``calcworld.sidecar_source`` set to the absolute sidecar path.

 Raises:
 SidecarError: listing every problem (missing upload source or gold, missing pin, sha256
 mismatch, seed not in the seed table, a copied seed value differing from the table).
 """
    call = _call(call)
    root = str(call.root)
    src = sidecar_path(seed_or_path, call)
    sc = copy.deepcopy(_load_json(src))
    problems: list[str] = []
    for step in sc.get("config", []):
        if step.get("type") == "upload_file":
            for f in step["parameters"]["files"]:
                f["local_path"] = _abs(f["local_path"], root)
                if not os.path.exists(f["local_path"]):
                    problems.append("missing upload source %s" % f["local_path"])
    exp = sc.get("evaluator", {}).get("expected")
    if exp and exp.get("type") == "local_file":
        exp["path"] = _abs(exp["path"], root)
        if not os.path.exists(exp["path"]):
            problems.append("missing gold %s" % exp["path"])
    cw = sc.get("calcworld", {})
    for key in ("calc_ops", "notify_script"):
        if key in cw and "local_path" in cw[key]:
            cw[key]["local_path"] = _abs(cw[key]["local_path"], root)
    if verify and not problems:
        files = [
            f
            for st in sc["config"]
            if st.get("type") == "upload_file"
            for f in st["parameters"]["files"]
        ]
        by_vm = {f["path"]: f["local_path"] for f in files}
        pins = [
            (by_vm.get(cw.get("file")), cw.get("input_sha256"), "input"),
            (exp["path"] if exp else None, cw.get("gold_sha256"), "gold"),
            (cw.get("calc_ops", {}).get("local_path"), cw.get("calc_ops", {}).get("sha256"), "calc_ops.py"),
            (cw.get("notify_script", {}).get("local_path"), cw.get("notify_script", {}).get("sha256"), "notify.py"),
        ]
        world = call.app_ops() if callable(getattr(call, "app_ops", None)) else None
        if world is not None:  # the world's package is pinned in place of calc_ops.py
            pins = [p for p in pins if p[2] != "calc_ops.py"]
            problems += _app_ops_problems(world, cw.get("app_ops"))
        for path, pin, name in pins:
            if path is None or pin is None:
                problems.append("no pin or path for %s" % name)
            elif _sha(path) != pin:
                problems.append("sha256 mismatch for %s (%s)" % (name, path))
        seeds = _load_json(str(call.desktop_path("seeds")))["seeds"]
        rec = seeds.get(cw.get("seed"))
        if rec is None:
            problems.append("seed %r not in the seed table" % cw.get("seed"))
        else:
            for k, v in cw.items():
                if k in rec and not isinstance(v, dict) and not isinstance(rec[k], dict) and v != rec[k]:
                    problems.append("calcworld.%s differs from the seed table" % k)
    if problems:
        raise SidecarError("%s: %s" % (src, "; ".join(problems)))
    sc["calcworld"]["sidecar_source"] = src
    return sc


def _app_ops_problems(world: Any, block: Any) -> list[str]:
    """Problems between a sidecar's ``calcworld.app_ops`` pins and the package the call loaded."""
    if not isinstance(block, dict):
        return ["no app_ops pins (calcworld.app_ops) for the world's VM-side ops"]
    problems = []
    if block.get("table_sha256") != world.table_sha256:
        problems.append("app_ops table_sha256 %r differs from the op table's %r" % (
            block.get("table_sha256"), world.table_sha256))
    return problems + world.verify_files(list(block.get("files") or []))


def main(argv: Optional[list[str]] = None) -> int:
    """``--world <name or path> <seed|path> [--full]``; prints one JSON line; 0 ok, 1 error, 2 usage."""
    from tau2.desktop.call import open_call

    ap = argparse.ArgumentParser(prog="python -m tau2.domains.calc.sidecar")
    ap.add_argument("--world", required=True)
    ap.add_argument("seed")
    ap.add_argument("--full", action="store_true")
    args = ap.parse_args(argv)
    try:
        sc = load_sidecar(args.seed, open_call(args.world))
    except SidecarError as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 1
    if args.full:
        print(json.dumps(sc, indent=1, ensure_ascii=True))
    else:
        files = [f["local_path"] for st in sc["config"] if st["type"] == "upload_file" for f in st["parameters"]["files"]]
        print(json.dumps({"ok": True, "id": sc["id"], "uploads": files, "expected": sc["evaluator"]["expected"]["path"]},
                         ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
