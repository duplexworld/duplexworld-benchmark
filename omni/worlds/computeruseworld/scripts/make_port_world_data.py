# build the harness's world data for ComputerUseWorld's validation port of SheetsWorld task 1 (seed table, task entry, sidecar)
"""The files the harness's desktop runtime reads for a call (``world.yaml`` ``desktop.paths``), for the one scenario
that runs today, ``port_sheets_task1`` (a port of SheetsWorld's task1_scenario1, scenario number 100).

Plain version: the harness still takes a call's start, pop-up texts and pointing spots from a seed table and a
"sidecar" file per task, as SheetsWorld does. This script writes them for the port from the port's scenario file and
SheetsWorld's own seed "1" (the same OSWorld task), changed only where the ComputerUseWorld VM differs: the app ops
package is pinned instead of calc_ops.py, notify.py runs from /home/user/.cuw, and the pointing spot is located
with ``calc.locate``. It also copies four SheetsWorld files the runtime needs (grader rules, the VM's measured notes,
the agent's Stage 0 decisions, the in-call grader's diagnostics), each with its sha256 recorded in
``data/world/PROVENANCE.json``.

Run it again whenever the app ops package, the op table, notify.py or the port scenario changes (the sidecar pins
them; a stale pin fails the call at load). ``--check`` writes nothing and exits 1 when a file would change.

    python scripts/make_port_world_data.py [--check]
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import shutil
import sys
from pathlib import Path

WORLD = Path(__file__).resolve().parents[1]
SHEETS = WORLD.parent / "sheetsworld"
SCENARIO = "port_sheets_task1"
SEED = "100"
BASE_TASK_ID = "cuw_port"
DATA = f"data/scenarios/{SCENARIO}"
NOTIFY_VM = "/home/user/.cuw/notify.py"
SHEETS_SEED = "1"
COPIES = {  # world file: SheetsWorld source (read only)
    "data/world/rules.json": "data/world/rules.json",
    "data/world/vm_notes.json": "data/world/vm_notes.json",
}


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _dump(obj) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=True) + "\n"


def _world_ops():
    sys.path.insert(0, str(WORLD.parent.parent / "harness" / "src"))
    from tau2.desktop.app_ops import load_world_ops

    return load_world_ops(WORLD, {"op_table": "data/apps/op_table.json", "package_dir": "src/vm/app_ops"})


def _build() -> dict[str, str]:
    import yaml

    doc = yaml.safe_load((WORLD / "config/scenarios" / f"{SCENARIO}.yaml").read_text())
    s_seeds = json.loads((SHEETS / "data/world/seeds.json").read_text())
    s_rec = s_seeds["seeds"][SHEETS_SEED]
    s_side = json.loads((SHEETS / "data/scenarios/task1_scenario1/sidecar.json").read_text())
    s_tasks = json.loads((SHEETS / "data/world/tasks.json").read_text())
    ops = _world_ops()
    popups = {p["id"]: p for p in doc.get("popups") or []}
    colleague, reminder = popups["priya_fix"], popups["calendar_reminder"]
    start = doc["start"]["files"][0]
    gold = f"{DATA}/gold/2_SalesRep_gt1.xlsx"
    inp = f"{DATA}/{start['src']}"
    assert _sha(WORLD / inp) == start["sha256"] == s_rec["input_sha256"], "the port's start file is not SheetsWorld's"
    assert _sha(WORLD / gold) == s_rec["gold_sha256"], "the port's answer key is not SheetsWorld's"
    target = doc["point_targets"]["chart_spot"]["anchor"]

    # ---- the seed record: SheetsWorld's seed 1, the port's paths, its pop-up texts and a calc.locate region
    rec = copy.deepcopy(s_rec)
    rec.update({
        "seed": SEED, "seed_int": int(SEED), "world": "computeruseworld", "scenario": SCENARIO,
        "input": inp, "gold": gold,
        "osworld": dict(rec["osworld"], task_json=f"{DATA}/osworld/osworld_task.json"),
        "notification_text": {"title": colleague["title"], "body": colleague["body"], "persist_s": 25.0},
        "distractor_notification": {"notify_id": reminder["id"], "title": reminder["title"], "body": reminder["body"],
                                    "persist_s": 25.0},
        "regions": {
            "pt:chart_spot": {
                "describe": "the empty cell J16 right of the table, where the user wants the bar chart ('right here'), "
                            "on the sheet in view whatever its name; located by calc.locate",
                "resolve": {"op": "calc.locate", "args": {"anchor": dict(target, aim_x=0.5, aim_y=0.5)}},
                "sheet": None, "aim_from": "aim",
                "wiggle": {"op": "calc.locate", "args": {"anchor": dict(target, aim_x=0.75, aim_y=0.5)}},
            },
        },
    })
    seeds = {"note": "ComputerUseWorld's seed table for the harness (scripts/make_port_world_data.py; never edited by "
                     "hand): the validation port only (scenario 100). The six cells' scenarios do not run through "
                     "the seed table yet.",
             "base_seed": s_seeds["base_seed"], "pilot_seed": SEED, "notification": dict(rec["notification_text"]),
             "notify_fallback_base_s": s_seeds["notify_fallback_base_s"],
             "generator": {"script": "scripts/make_port_world_data.py", "from": "sheetsworld data/world/seeds.json "
                                                                                "record 1"},
             "seeds": {SEED: rec}}

    # ---- the sidecar: SheetsWorld's seed 1 sidecar on the ComputerUseWorld VM
    side = copy.deepcopy(s_side)
    side["id"] = BASE_TASK_ID
    side["instruction"] = ("Voice task: the request is spoken by the simulated user (ComputerUseWorld validation port "
                           "of SheetsWorld scenario 1, OSWorld task %s); there is no written instruction." % rec["osworld"]["id"])
    side["source"] = "computeruseworld-%s from sheetsworld-1 (OSWorld %s)" % (SEED, rec["osworld"]["id"])

    def bash(cmd):
        return {"type": "execute", "parameters": {"command": ["bash", "-c", cmd]}}

    ping = json.dumps({"op": "core.ping", "args": {}, "lock_wait_s": 20.0})
    side["config"] = [
        s_side["config"][0],  # stop any soffice and its lock file
        {"type": "upload_file", "parameters": {"files": [
            {"local_path": inp, "path": start["dst"]},
            {"local_path": "src/vm/notify.py", "path": NOTIFY_VM},
        ] + [{"local_path": str(Path(f["local_path"]).relative_to(WORLD)), "path": f["path"]}
             for f in ops.upload_files()]}},
        s_side["config"][2],  # LibreOffice's first-start prompts off
        s_side["config"][3],  # soffice with the UNO socket, the start file open
        {"type": "execute", "parameters": {"command": ["/usr/bin/python3", f"{ops.vm_package_dir}/core.py", ping]}},
        s_side["config"][5], s_side["config"][6], s_side["config"][7],
    ]
    side["evaluator"]["expected"]["path"] = gold
    cw = side["calcworld"]
    cw.update({"world": "computeruseworld", "task_id": BASE_TASK_ID, "seed": SEED, "seed_int": int(SEED),
               "seeds_file": "data/world/seeds.json", "app_ops": ops.sidecar_block()})
    cw.pop("calc_ops", None)
    cw["notify_script"] = {"local_path": "src/vm/notify.py", "vm_path": NOTIFY_VM, "sha256": _sha(WORLD / "src/vm/notify.py")}
    tail = ["--urgency", "2", "--expire-ms", "0", "--bus", "unix:path=/run/user/1000/bus", "--display", ":0"]
    for key, p in (("notification", colleague), ("distractor_notification", reminder)):
        n = cw[key]
        n.update({"title": p["title"], "body": p["body"], "persist_s": 25.0,
                  "show_argv": ["/usr/bin/python3", NOTIFY_VM, "show", "--title", p["title"], "--body", p["body"]] + tail,
                  "close_argv_template": ["/usr/bin/python3", NOTIFY_VM, "close", "--id", "{id}"] + tail[4:]})
    cw["distractor_notification"]["notify_id"] = reminder["id"]

    # ---- the task entry: SheetsWorld's, renamed (the user's text comes from the call's prompts)
    task = copy.deepcopy(s_tasks[0])
    task["id"] = BASE_TASK_ID
    task["description"]["purpose"] = ("ComputerUseWorld validation port of SheetsWorld scenario 1 (OSWorld Calc task "
                                      "0326d92d): the same task on the ComputerUseWorld VM with its app tools.")
    task["description"]["notes"] = ("Seed-neutral entry expanded per seed by the calc task loader (seed 100, scenario "
                                    "port_sheets_task1; the user reads the scenario's user_prompt through the harness "
                                    "prompt build, not this entry).")
    task["initial_state"]["initialization_actions"][0]["arguments"] = {"osworld_task": f"{DATA}/sidecar.json"}

    out = {"data/world/seeds.json": _dump(seeds), f"{DATA}/sidecar.json": _dump(side),
           "data/world/tasks.json": _dump([task])}
    prov = {"note": "Files copied unchanged from SheetsWorld by scripts/make_port_world_data.py (read only there).",
            "copies": {dst: {"from": f"worlds/sheetsworld/{src}", "sha256": _sha(SHEETS / src)} for dst, src in COPIES.items()}}
    out["data/world/PROVENANCE.json"] = _dump(prov)
    return out


DECISIONS_SRC = "experiments/world/setups_built/decisions.json"
WORLD_ACCEPTS = {"bundle_video_zoom": True,  # the lead, 2026-10-19: the project's one approved port call
                 "bundle_video": True,       # the lead, 2026-10-20: the project's 12 scenario calls, video only
                 "bundle_none": True,        # the lead, 2026-10-21: the project's voice-only batch, frames, zoom and screen text off
                 "bundle_video_zoom_cues_all": True}  # the lead, 2026-11-03: The maintainers chose cues=all for dw_pilot (S2 with every cue on)


def build() -> dict[str, str]:
    out = _build()
    dec = json.loads((SHEETS / DECISIONS_SRC).read_text())
    dec["accepts"] = {**dec.get("accepts", {}), **WORLD_ACCEPTS}
    out["data/world/agent_decisions.json"] = json.dumps(dec, indent=1) + "\n"
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 when a file is stale")
    a = ap.parse_args(argv)
    stale = []
    for dst, src in COPIES.items():
        p = WORLD / dst
        if not p.is_file() or p.read_bytes() != (SHEETS / src).read_bytes():
            stale.append(dst)
            if not a.check:
                p.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(SHEETS / src, p)
    for rel, text in build().items():
        p = WORLD / rel
        if not p.is_file() or p.read_text() != text:
            stale.append(rel)
            if not a.check:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text)
    print(json.dumps({"ok": not (a.check and stale), "stale" if a.check else "written": stale}))
    return 1 if a.check and stale else 0


if __name__ == "__main__":
    sys.exit(main())
