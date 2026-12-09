#!/usr/bin/env python3
"""Run your model on a world's tasks (a few, a whole world, or all five worlds), several calls at a time.

Plain version: each world has its own "make one call" command. This script applies the right one to every task you ask
for, a few at a time, with the same user simulator and settings the benchmark uses, and writes the calls where the world
normally writes them. It prints the commands and runs nothing unless you add ``--go``. **Every call that runs is billed**
(the user simulator, the judge, the user's voice, and your model if it is a paid API).

One line to say out loud: "one command per call, the same recipe in every world, so a model only changes the one name."

  # preview: the commands for the first 2 Smart home tasks, trial 1
  python tools/evaluate/run_slice.py --world smart_home --model my-model --port 8800 --limit 2 --trial 1
  # one task, for real
  python tools/evaluate/run_slice.py --world pedestrian --model my-model --port 8800 --tasks ped_e01 --trial 1 --go
  # a whole world, three at a time, trial 2 (the second user voice)
  python tools/evaluate/run_slice.py --world minecraft --model my-model --port 8800 --par 3 --trial 2 --go
  # all five worlds
  python tools/evaluate/run_slice.py --world all --model my-model --port 8800 --trial 1 --go

Before ``--go``: the bridge for your model is running on 127.0.0.1:<port> (``/healthz`` answers), the model is registered
(tools/evaluate/register_model.py), the keys are in place, and the world's own services are up (docs/EVALUATE_YOUR_MODEL.md,
section "Requirements per world"). The user's voice follows the trial as in the paper: trial 1 Jessica, 2 Sarah, 3 Roger
(``DWO_USER_PERSONA``). Computer use runs each call on its own VM slot (21 and up, one per parallel worker).
A call name ``<prefix>t<trial>_<task>`` is skipped when a record with that name already exists, so a stopped batch restarts
where it stopped.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import os
import shlex
import subprocess
import sys
import threading
from pathlib import Path

OMNI = Path(__file__).resolve().parents[2]
PY = os.environ.get("DWO_PY", str(OMNI / "var" / "envs" / "tau2av" / "bin" / "python"))
WORLDS = ["computer_use", "smart_home", "minecraft", "pedestrian", "in_car"]
PERSONA = {1: "jessica", 2: "sarah", 3: "roger"}
LIVE_PATH = "/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
FOLDER = {"computer_use": "worlds/computeruseworld", "smart_home": "worlds/homeworld", "minecraft": "worlds/minecraftworld",
          "pedestrian": "worlds/pedestrianworld", "in_car": "worlds/drivingworld"}
LOCK = threading.Lock()


def sh(parts) -> str:
    return " ".join(shlex.quote(str(p)) for p in parts)


def call_commands(world: str, task: str, name: str, a, slot: int | None) -> tuple[list[tuple[str, Path, dict]], Path]:
    """The commands of one call: (shell command, working folder, extra environment) in order; and the record folder to score."""
    w = OMNI / FOLDER[world]
    base_env = {"PYTHONNOUSERSITE": "1", "TMPDIR": str(OMNI / "var" / "tmp"), "DWO_USER_PERSONA": PERSONA.get(a.trial, "jessica"),
                "LIVE_BRIDGE_KEY": "local"}
    endpoint = f"ws://127.0.0.1:{a.port}{LIVE_PATH}"
    pyc = f"env PYTHONNOUSERSITE=1 {PY} -s"
    if world == "computer_use":
        lab = {"LAB_DUPLEX_USER": "1", "LAB_USER_TTS_MODEL": "eleven_v4_turbo", "LAB_CUTIN_DEADLINE_S": "inf", "LAB_SOUND": "0",
               "LAB_BYSTANDERS": "off", "LAB_LIVE_BYSTANDER": "off", "LAB_EVENT_SCHEDULE": "off"}
        prices = [f"prices.gemini_live.{k}={v}" for k, v in (("audio_in_per_mtok", a.price_audio_in), ("image_video_in_per_mtok", a.price_image_in),
                  ("text_in_per_mtok", a.price_text_in), ("audio_out_per_mtok", a.price_audio_out), ("text_out_per_mtok", a.price_text_out))]
        args = ["--slot", slot, "--set", "zoom=true", "--set", "cues=all", "--calc-set", "user.tts.model=eleven_v4_turbo",
                "--calc-set", "prices.tts.per_kchar_usd=0.04", "--audio-native-model", a.model, "--calc-set", f"live.endpoint={endpoint}",
                "--calc-set", f"live.model={a.model}", "--calc-set", "live.api_key_env=LIVE_BRIDGE_KEY", "--calc-set", "live.setup_timeout_s=60"]
        for p in prices:
            args += ["--calc-set", p]
        rec = OMNI / "var" / "runs" / "computeruseworld" / "scenarios" / task / "video_zoom_cues_all"
        cmds = [
            (sh(["bash", w / "scripts" / "vm_up.sh", slot, "--owner", a.vm_owner, "--fresh", "--disk", a.vm_disk]), OMNI, base_env),
            (sh(["bash", OMNI / "harness" / "duplex_user" / "tools" / "run_lab_episode.sh", task, name, *args]), OMNI, {**base_env, **lab}),
            (sh(["bash", w / "scripts" / "vm_down.sh", slot, "--owner", a.vm_owner]), OMNI, base_env),
            (f"{pyc} {w / 'scripts' / 'evaluate.py'} score {rec}/{name}", OMNI / "harness", {**base_env, "PYTHONPATH": str(OMNI / "harness" / "src")}),
        ]
        return cmds, rec / name
    if world == "smart_home":
        cmd = sh([*pyc.split(), "scripts/run_call.py", task, "--set", "zoom=true", "--live", "--thor-timeout-s", 120, "--model", a.model,
                  "--bridge-port", a.port, "--name", name])
        return [(cmd, w, base_env)], w / "experiments" / "scenarios" / task
    if world == "pedestrian":
        cmd = sh([*pyc.split(), "scripts/run_call.py", task, "--live", "--model", a.model, "--bridge-port", a.port, "--no-render", "--name", name])
        return [(cmd, w, {**base_env, "DWO_NL_JUDGE": "live"})], w / "experiments" / "scenarios" / task
    if world == "minecraft":
        cmd = sh(["bash", "scripts/run_call.sh", task, "--live", "--model", f"models/{a.model}", "--name", name])
        return [(cmd, w, {**base_env, "MCW_AGENT_ENDPOINT": endpoint})], w / "experiments" / "scenarios" / task
    cmd = sh([*pyc.split(), "scripts/run_drive.py", task, "--live", "--name", name])
    return [(cmd, w, {**base_env, "CALIFORNIAWORLD_LIVE_GO_AHEAD": "1", "CALIFORNIAWORLD_ASSISTANT_MODEL": a.model})], w / "experiments" / "scenarios" / task


def already_done(world: str, rec: Path, name: str) -> bool:
    if world == "computer_use":
        return (rec / name).exists() if rec.name != name else rec.exists()
    return any(rec.glob(f"*/{name}/record"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--world", required=True, choices=WORLDS + ["all"])
    ap.add_argument("--model", required=True, help="the model name you registered (register_model.py)")
    ap.add_argument("--port", type=int, required=True, help="the live bridge's port on 127.0.0.1")
    ap.add_argument("--tasks", nargs="+", help="task ids (default: every task of the world from tasks/<world>.txt)")
    ap.add_argument("--limit", type=int, help="only the first N tasks")
    ap.add_argument("--trial", type=int, default=1, choices=[1, 2, 3], help="trial number; sets the user's voice and the call name")
    ap.add_argument("--prefix", default="mine_", help="call-name prefix; the call is named <prefix>t<trial>_<task>")
    ap.add_argument("--par", type=int, default=1, help="calls at once (open models on one GPU: 1)")
    ap.add_argument("--slot0", type=int, default=21, help="Computer use: first VM slot (workers use slot0, slot0+1, ...)")
    ap.add_argument("--vm-owner", default="lead", help="Computer use: the owner id vm_up.sh accepts")
    ap.add_argument("--vm-disk", default="cuw.qcow2")
    for k, d in (("audio_in", 0.0), ("image_in", 0.0), ("text_in", 0.0), ("audio_out", 1.0), ("text_out", 0.0)):
        ap.add_argument(f"--price-{k.replace('_', '-')}", type=float, default=d,
                        help="Computer use only: USD per million units for the ledger (defaults: micro-dollar reporting, audio_out 1.0)")
    ap.add_argument("--go", action="store_true", help="really run (billed); without it the commands are only printed")
    a = ap.parse_args()

    worlds = WORLDS if a.world == "all" else [a.world]
    jobs = []
    for world in worlds:
        listed = [t.strip() for t in (OMNI / "tasks" / f"{world}.txt").read_text().splitlines() if t.strip()]
        tasks = a.tasks if (a.tasks and a.world != "all") else listed
        if a.tasks and a.world == "all":
            tasks = [t for t in a.tasks if t in listed]
        bad = [t for t in tasks if t not in listed]
        if bad:
            print(f"not in tasks/{world}.txt: {bad}", file=sys.stderr)
            return 2
        tasks = tasks[: a.limit] if a.limit else tasks
        jobs += [(world, t) for t in tasks]
    print(f"# {len(jobs)} call(s), model {a.model} on port {a.port}, trial {a.trial} (voice {PERSONA[a.trial]}), {a.par} at a time"
          + ("" if a.go else "  [preview: nothing runs without --go]"))

    free_slots = list(range(a.slot0, a.slot0 + a.par))

    def run(job):
        world, task = job
        name = f"{a.prefix}t{a.trial}_{task}"
        slot = None
        if world == "computer_use":
            with LOCK:
                slot = free_slots.pop(0)
        try:
            cmds, rec = call_commands(world, task, name, a, slot)
            if a.go and already_done(world, rec, name):
                print(f"skip {world} {task}: {name} already recorded")
                return 0
            rc = 0
            for cmd, cwd, env in cmds:
                print(f"[{world} {task}] cd {cwd.relative_to(OMNI) if cwd != OMNI else '.'} && " + " ".join(f"{k}={v}" for k, v in env.items() if k not in ("PYTHONNOUSERSITE", "TMPDIR")) + " " + cmd, flush=True)
                if a.go:
                    log = OMNI / "var" / "runs" / "logs"
                    log.mkdir(parents=True, exist_ok=True)
                    with open(log / f"{name}.log", "a") as lf:
                        r = subprocess.run(cmd, shell=True, cwd=cwd, env={**os.environ, **env}, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT)
                    rc = rc or r.returncode
            if a.go:
                print(f"done {world} {task} rc={rc}  (log var/runs/logs/{name}.log)", flush=True)
            return rc
        finally:
            if slot is not None:
                with LOCK:
                    free_slots.append(slot)

    with cf.ThreadPoolExecutor(max_workers=max(1, a.par)) as ex:
        rcs = list(ex.map(run, jobs))
    return 1 if any(rcs) else 0


if __name__ == "__main__":
    sys.exit(main())
