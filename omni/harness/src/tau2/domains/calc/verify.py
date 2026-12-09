# python -m tau2.domains.calc.verify, the C-25 MANIFEST and completion-marker check
"""``python -m tau2.domains.calc.verify PATH [PATH ...]`` (C-25, C-26, I-13).

PATH is either one episode's ``calc/`` directory (it holds ``run_meta.json``) or any directory above
it, such as a call's ``record`` folder (``<world>/experiments/scenarios/<scenario>/<label>/<call>/record``) that the C-25 example
passes. Every ``artifacts/task_<id>/sim_<uuid>/calc`` directory below it is verified with
``tau2.domains.calc.runlog.verify_run_dir``.

Exit code 0 only when at least one calc directory was found and every one verifies; 1 otherwise.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Optional

from tau2.domains.calc.runlog import MANIFEST_FILE, RUN_META_FILE, verify_run_dir


def find_calc_dirs(path: Path | str) -> list[Path]:
    """The calc directories at or below ``path``, sorted.

 A directory counts when it is itself a calc directory (holds ``run_meta.json`` or
 ``MANIFEST.sha256``, or is named ``calc``) or when it matches ``artifacts/task_*/sim_*/calc``
 below ``path``. An incomplete episode (no ``run_meta.json``) is still returned so that the
 check reports it rather than skipping it.
 """
    root = Path(path)
    if not root.is_dir():
        return []
    if (
        (root / RUN_META_FILE).exists()
        or (root / MANIFEST_FILE).exists()
        or root.name == "calc"
    ):
        return [root]
    found = {p for p in root.glob("**/artifacts/task_*/sim_*/calc") if p.is_dir()}
    return sorted(found)


def verify_paths(paths: Sequence[Path | str]) -> dict[str, list[str]]:
    """Map each calc directory found (or each PATH with none) to its problems; empty means OK."""
    report: dict[str, list[str]] = {}
    for raw in paths:
        dirs = find_calc_dirs(raw)
        if not dirs:
            report[str(raw)] = ["no calc directory found (expected artifacts/task_*/sim_*/calc)"]
            continue
        for d in dirs:
            report[str(d)] = verify_run_dir(d)
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m tau2.domains.calc.verify",
        description="Check MANIFEST.sha256 and the run_meta.json completion marker of calc episodes.",
    )
    ap.add_argument("paths", nargs="+", type=Path, help="a calc/ directory or any directory above one")
    args = ap.parse_args(argv)
    report = verify_paths(args.paths)
    n_bad = 0
    for where, problems in report.items():
        if problems:
            n_bad += 1
            print(f"FAIL {where}")
            for p in problems:
                print(f"  {p}")
        else:
            print(f"OK   {where}")
    print(f"{len(report) - n_bad} of {len(report)} verified")
    return 0 if n_bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
