# run OSWorld config steps against a ComputerUseWorld VM through OSWorld's own SetupController, unmodified.
"""OSWorld config steps, run the way OSWorld runs them.

Plain words: an OSWorld task starts with a short list of steps ("download this file", "open it", "start Chrome").
When a stage keeps those steps, we hand them to OSWorld's own code, unchanged, so the desktop starts exactly as it
does in OSWorld.

OSWorld's code needs OSWorld's venv (playwright for the Chrome steps). In that venv this module runs the steps in
process; anywhere else `run_steps` starts that venv's python on this same file and passes the job as JSON on stdin.

Differences from DesktopEnv, all on purpose and recorded in docs/VM.md:
- each step is run alone (`setup([step])`), so one failing step is reported and the rest still run, as SheetsWorld's
 vm_probe does;
- downloads go through a persistent cache (CUW_OSWORLD_CACHE), so an OSWorld file is fetched from the internet once;
- the VM is ours (vm_up.sh), so the controller gets the slot's loopback ports, not a DesktopEnv provider.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

WORLD = Path(__file__).resolve().parents[3]
HARNESS = WORLD.parents[1] / "harness"
OSWORLD_ROOT = Path(os.environ.get("CUW_OSWORLD_ROOT", str(HARNESS / "third_party" / "OSWorld")))
OSWORLD_PY = os.environ.get("CUW_OSWORLD_PY") or str(Path(os.environ.get("DWO_ROOT", WORLD.parents[1])) / "var/envs/osworld-calc/bin/python")
CACHE_DIR = os.environ.get("CUW_OSWORLD_CACHE", "var/cuw/osworld_cache")
CLIENT_PASSWORD = "password"  # OSWorld's docker image (DesktopEnv's client_password for docker)

# step types OSWorld's SetupController implements that make sense offline; anything else is refused up front
KNOWN_TYPES = {"download", "upload_file", "change_wallpaper", "open", "launch", "execute", "execute_with_verification",
               "command", "sleep", "activate_window", "close_window", "chrome_open_tabs", "chrome_close_tabs",
               "update_browse_history", "proxy", "chrome_inject_js"}
REFUSED_TYPES = {"googledrive", "login", "tidy_desktop", "act", "replay"}


def check_steps(steps: list[dict]) -> list[str]:
    """Problems with a list of OSWorld config steps (empty when fine). Pure, for the scenario validator."""
    errs = []
    if not isinstance(steps, list):
        return ["osworld_config must be a list"]
    for i, st in enumerate(steps):
        if not isinstance(st, dict) or "type" not in st or not isinstance(st.get("parameters", {}), dict):
            errs.append("osworld_config[%d]: needs type and a parameters mapping" % i)
            continue
        t = st["type"]
        if t in REFUSED_TYPES:
            errs.append("osworld_config[%d]: type %r needs an online account or is not implemented by OSWorld" % (i, t))
        elif t not in KNOWN_TYPES:
            errs.append("osworld_config[%d]: unknown type %r" % (i, t))
        if t == "proxy":
            errs.append("osworld_config[%d]: proxy steps are dropped in ComputerUseWorld (no proxy pool)" % i)
    return errs


def _controller(base_url: str, chromium_port: int, vlc_port: int, cache_dir: str):
    from desktop_env.controllers.setup import SetupController  # OSWorld, unmodified
    u = urlparse(base_url)
    os.makedirs(cache_dir, exist_ok=True)
    return SetupController(vm_ip=u.hostname, server_port=u.port, chromium_port=chromium_port, vlc_port=vlc_port,
                           cache_dir=cache_dir, client_password=CLIENT_PASSWORD, screen_width=1920,
                           screen_height=1080)


def run_in_process(job: dict) -> dict:
    ctl = _controller(job["base_url"], job["chromium_port"], job["vlc_port"], job.get("cache_dir") or CACHE_DIR)
    out = []
    ok = True
    for st in job["steps"]:
        t0 = time.time()
        try:
            r = bool(ctl.setup([st]))
            out.append({"type": st["type"], "ok": r, "s": round(time.time() - t0, 2)})
            ok = ok and r
        except Exception as e:  # noqa: BLE001 - recorded; the remaining steps still run
            out.append({"type": st["type"], "ok": False, "s": round(time.time() - t0, 2),
                        "error": ("%s: %s" % (type(e).__name__, e))[:500]})
            ok = False
    return {"ok": ok, "steps": out}


def _have_osworld() -> bool:
    try:
        import desktop_env.controllers.setup  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def run_steps(steps: list[dict], base_url: str, chromium_port: int, vlc_port: int,
              cache_dir: Optional[str] = None, timeout_s: float = 1800.0) -> dict:
    """Run OSWorld config steps; in process when OSWorld imports here, else in OSWorld's venv."""
    if not steps:
        return {"ok": True, "steps": []}
    errs = check_steps(steps)
    if errs:
        return {"ok": False, "steps": [], "error": "; ".join(errs)}
    job = {"base_url": base_url, "chromium_port": chromium_port, "vlc_port": vlc_port,
           "cache_dir": cache_dir or CACHE_DIR, "steps": steps}
    if _have_osworld():
        return run_in_process(job)
    env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONPATH=str(OSWORLD_ROOT),
               TMPDIR=os.environ.get("TMPDIR", "var/tmp"))
    p = subprocess.run([OSWORLD_PY, "-s", __file__], input=json.dumps(job), capture_output=True, text=True,
                       env=env, timeout=timeout_s)
    for line in reversed(p.stdout.strip().splitlines()):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    return {"ok": False, "steps": [], "error": "OSWorld runner exit %s: %s" % (p.returncode, p.stderr[-800:])}


if __name__ == "__main__":
    job: dict[str, Any] = json.loads(sys.stdin.read())
    print(json.dumps(run_in_process(job)))
