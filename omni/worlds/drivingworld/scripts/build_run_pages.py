# build a finished voice/vision drive's video, whole-trip map and demo page in one step, the moment a
# call ends (run.py spawns this detached; it never blocks or fails the call). No billed call, no network, no model.
"""Usage: $PY scripts/build_run_pages.py experiments/scenarios/<id>/<voice or video>/<name>/record [--software]

Runs the two offline steps a person runs by hand after a drive, in order:
 1. scripts/film_drive.py: the 3D driver's view filmed from the record and muxed with the call's voices
 (``media/drive.mp4``). Drawn on the GPU by default (``CALIFORNIAWORLD_RENDER=gpu``);
 if that fails it falls back to software drawing once, so a page is still built.
 2. scripts/make_demo.py: the demo page beside the record (``page/index.html``), which carries the player, the
 whole-trip map (from the drive's chunk), both voices, the scores and the prompts.

Each step is isolated: a failure in one is logged to ``<name>/auto_build.log`` and the next step still runs, so the
page is built even when the film cannot be. The drive's record is never touched. ``--software`` skips the GPU try.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(label: str, argv: list, env: dict, logf) -> int:
    """One step as its own process; its output tees to the log; returns the exit code (never raises)."""
    logf.write(f"\n=== {label} :: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} ===\n")
    logf.write("  " + " ".join(str(a) for a in argv) + "\n")
    logf.flush()
    try:
        p = subprocess.run(argv, env=env, cwd=str(ROOT), stdout=logf, stderr=subprocess.STDOUT, timeout=3600)
        logf.write(f"  exit {p.returncode}\n")
        logf.flush()
        return p.returncode
    except Exception as e:  # a crashed or timed-out step must not stop the next one
        logf.write(f"  step raised: {e!r}\n")
        logf.flush()
        return 1


def build(record: Path, software_only: bool = False) -> dict:
    record = Path(record).resolve()
    run_dir = record.parent
    log_path = run_dir / "auto_build.log"
    base_env = {**os.environ}
    # make sure the harness and the package resolve for the child, whatever launched the parent
    pp = base_env.get("PYTHONPATH", "")
    harness_src = str((ROOT / ".." / ".." / "harness" / "src").resolve())
    for p in (harness_src, str(ROOT / "src")):
        if p not in pp.split(os.pathsep):
            pp = p + (os.pathsep + pp if pp else "")
    base_env["PYTHONPATH"] = pp
    result = {"record": str(record), "film": None, "page": None}
    with open(log_path, "a") as logf:
        logf.write(f"\n##### build_run_pages {record} #####\n")
        # ---- 1. the video, on the GPU, falling back to software once ----
        film_argv = [sys.executable, str(ROOT / "scripts" / "film_drive.py"), str(record)]
        code = 1
        if not software_only:
            code = _run("film_drive (gpu)", film_argv, {**base_env, "CALIFORNIAWORLD_RENDER": "gpu"}, logf)
        if code != 0:
            soft_env = {**base_env, "CALIFORNIAWORLD_RENDER": "soft"}  # software drawing (unset is now the GPU first)
            code = _run("film_drive (software)", film_argv, soft_env, logf)
        result["film"] = (code == 0)
        # ---- 2. the demo page (built even if the film failed: the page still shows the drive) ----
        page_argv = [sys.executable, str(ROOT / "scripts" / "make_demo.py"), str(record)]
        pcode = _run("make_demo", page_argv, base_env, logf)
        result["page"] = (pcode == 0)
        logf.write(f"\n##### done: film={result['film']} page={result['page']} #####\n")
    # (after film/page exist, push the whole trial folder to blob duplex-world-omni/)
    try:
        tools = (ROOT / ".." / ".." / "tools").resolve()
        sys.path.insert(0, str(tools))
        from blob_backup_trial import launch as launch_blob_backup

        launch_blob_backup(run_dir)
        with open(log_path, "a") as logf:
            logf.write("blob backup launched\n")
    except Exception as e:  # noqa: BLE001
        with open(log_path, "a") as logf:
            logf.write(f"blob backup not launched ({type(e).__name__}: {e})\n")
    return result


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0].startswith("-"):
        raise SystemExit(__doc__)
    r = build(Path(args[0]), software_only="--software" in args)
    print(f"build_run_pages: film={r['film']} page={r['page']} ({r['record']})")
    raise SystemExit(0 if r["page"] else 1)
