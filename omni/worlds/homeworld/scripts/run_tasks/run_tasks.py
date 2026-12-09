# Smart home world: run its slice of the 360 tasks live, one call per task, through scripts/run_baseline.sh
"""Runs the tasks of ``tasks/smart_home.txt`` live on one model, up to ``MAXPAR`` at a time (default 2).

Run it from the package root (the folder that holds ``worlds/`` and ``var/``)::

    RUN_NAME=gptlive_run1 MODEL=gpt-live-1-azastra-medium var/envs/tau2av/bin/python -s worlds/homeworld/scripts/run_tasks/run_tasks.py
    TASKS=home_e01_cold_morning,home_e02_cooking_dinner ...   # only these tasks (default: all of tasks/smart_home.txt)

This is a billed run (the assistant, the user's voice and model, AI2-THOR). The model's bridge must already be up on
127.0.0.1 (see omni/SETUP.md). For each task it waits for a free slot, starts ``scripts/run_baseline.sh <task> <model>
<name>``, and afterwards reads the record's ``outcome.json`` and ``stages.json``. A task whose call folder already
exists is skipped, so a stopped batch continues where it left off. Create the file ``$RUN_LOG/STOP`` to stop after the
calls in flight. State and one log per task are written under ``RUN_LOG`` (default ``var/tmp/smart_home_run``).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

W = Path("worlds/homeworld")
TASK_LIST = Path("tasks/smart_home.txt")
NAME = os.environ.get("RUN_NAME", "run1")
MODEL = os.environ.get("MODEL", "gpt-live-1-azastra-medium")
BRIDGE_PORT = int(os.environ.get("BRIDGE_PORT", "8784"))
LOG = Path(os.environ.get("RUN_LOG", "var/tmp/smart_home_run"))
MAXPAR = int(os.environ.get("MAXPAR", "2"))
STATE = LOG / "state.json"
STOP = LOG / "STOP"


def now() -> str:
    return time.strftime("%H:%M:%S", time.gmtime())


def log(msg: str) -> None:
    print(f"{now()} {msg}", flush=True)


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.is_file() else {}


def save_state(st: dict) -> None:
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(STATE)


def bridge_active() -> tuple[bool, int]:
    """(ok, active sessions) of the model's bridge on 127.0.0.1."""
    try:
        d = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{BRIDGE_PORT}/healthz", timeout=5).read())
        return bool(d.get("ok")), int(d.get("active_sessions") or 0)
    except Exception:  # noqa: BLE001
        return False, 99


def call_dir(task: str) -> Path:
    return W / "experiments/scenarios" / task / "video_zoom" / NAME


def finish(task: str, st: dict) -> None:
    """After a call: read its outcome and stage verdicts."""
    row = st[task]
    rec = call_dir(task) / "record"
    if not (rec / "outcome.json").is_file():
        row.update(status="no_record", tries=int(row.get("tries") or 0) + 1)
        cd = call_dir(task)
        if cd.exists():  # a call refused before it began is not billed: move its folder aside so the task can run again
            cd.rename(cd.with_name(f"void_{NAME}_{time.strftime('%H%M%S', time.gmtime())}"))
        log(f"NO_RECORD {task} (try {row['tries']})")
        return
    o = json.loads((rec / "outcome.json").read_text())
    stg = json.loads((rec / "stages.json").read_text()) if (rec / "stages.json").is_file() else {}
    row.update(status="done", cost=round(float(o.get("spend_usd_total_this_run") or 0), 4), ended_by=o.get("ended_by"),
               episode_s=o.get("episode_s"), held=stg.get("n_stages_passed"), end=time.time())
    log(f"DONE {task} cost={row['cost']:.3f} held={row['held']} ended_by={row['ended_by']}")


def main() -> int:
    LOG.mkdir(parents=True, exist_ok=True)
    order = [x.strip() for x in TASK_LIST.read_text().splitlines() if x.strip()]
    if os.environ.get("TASKS"):
        order = [t for t in os.environ["TASKS"].split(",") if t in order]
    st = load_state()
    running: dict = {}
    last_start = 0.0
    todo = [t for t in order if st.get(t, {}).get("status") != "done"]
    log(f"batch {NAME} on {MODEL}: {len(order)} tasks, {len(order) - len(todo)} already done")
    hold_until = 0.0
    while todo or running:
        for t, p in list(running.items()):
            if p.poll() is not None:
                st[t]["rc"] = p.returncode
                del running[t]
                finish(t, st)
                save_state(st)
                if st[t].get("status") == "no_record" and int(st[t].get("tries") or 0) < 3:
                    todo.append(t)  # to the back of the queue, after a minute's pause
                    hold_until = time.time() + 60
        if STOP.exists() and not running:
            log("STOP file: no more calls")
            break
        if todo and len(running) < MAXPAR and not STOP.exists() and time.time() - last_start >= 35 and time.time() >= hold_until:
            ok, act = bridge_active()
            if not ok or act >= MAXPAR:  # the bridge may be shared: at most MAXPAR sessions in all
                time.sleep(10)
                continue
            t = todo.pop(0)
            if call_dir(t).exists():
                log(f"SKIP {t}: {call_dir(t)} exists")
                st[t] = {"status": "exists"}
                continue
            p = subprocess.Popen(["bash", str(W / "scripts/run_baseline.sh"), t, MODEL, NAME], env=dict(os.environ, BRIDGE_PORT=str(BRIDGE_PORT)),
                                 stdout=open(LOG / f"{t}.log", "w"), stderr=subprocess.STDOUT)
            running[t] = p
            st[t] = {"status": "running", "tries": int((st.get(t) or {}).get("tries") or 0), "start": time.time()}
            save_state(st)
            last_start = time.time()
            log(f"START {t} (in flight {len(running)})")
        time.sleep(5)
    log("CALLS DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
