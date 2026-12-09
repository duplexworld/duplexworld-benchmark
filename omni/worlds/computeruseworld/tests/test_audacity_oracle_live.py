# live replay of the audacity coverage oracles (DeskCraft's tasks) on VM, scored by DeskCraft's own checkers (opt in: CUW_B08_LIVE=1)
"""data/apps/coverage_audacity.json, replayed: each solvable DeskCraft Audacity task starts from its own files and
launch (Audacity 3.7.8 opened on the task's file) on a ComputerUseWorld VM (slot CUW_B08_SLOT, default 27, booted with
scripts/vm_up.sh), its oracle runs through app_ops, each result file is fetched as DeskCraft's vm_file getter fetches
it, and the task's own evaluator.py (standard library only) scores it.

 CUW_B08_LIVE=1 $PY -m pytest../worlds/computeruseworld/tests/test_audacity_oracle_live.py -q -p no:cacheprovider

Needs a DeskCraft clone in CUW_DESKCRAFT (default var/tmp/studio/DeskCraft): its task folders,
assets and per-task evaluators are read, never changed. Results go to CUW_B08_RUNS/audacity.json for the coverage file.
A test passes when every check of the exported audio passes, apart from the coverage row's checker_defects; the
project-file checks are recorded, not required (see the coverage file's plain text).
"""
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import pytest

WORLD = Path(__file__).resolve().parents[1]
LIVE = os.environ.get("CUW_B08_LIVE") == "1"
SLOT = int(os.environ.get("CUW_B08_SLOT", "27"))
DESKCRAFT = Path(os.environ.get("CUW_DESKCRAFT", "var/tmp/studio/DeskCraft"))
TASKS = DESKCRAFT / "evaluation_examples" / "examples_per_task" / "audacity"
RUNS = os.environ.get("CUW_B08_RUNS", "var/cuw/b08/coverage_runs")
COV = json.loads((WORLD / "data" / "apps" / "coverage_audacity.json").read_text(encoding="utf-8"))
SOLVABLE = [t for t in COV["tasks"] if t["status"] in ("solvable", "partial")]  # partial: reached, not as asked

pytestmark = pytest.mark.skipif(not (LIVE and TASKS.is_dir()),
                                reason="live VM replay: set CUW_B08_LIVE=1 and CUW_DESKCRAFT")

# Run inside the VM: Audacity closed for good (its crash recovery and the broker cleared), the task's launch, then
# start-up rule (docs/VM.md section 5): a main window, none "starting up", 1.5 s more.
RESTART = r'''
import glob, os, re, shutil, subprocess, time
subprocess.run(["pkill", "-x", "audacity"]); subprocess.run(["pkill", "-f", "[a]udacity.py --broker"])
time.sleep(1.5)
subprocess.run(["pkill", "-9", "-x", "audacity"]); subprocess.run(["pkill", "-9", "-f", "[c]rashpad_handler"])
for p in glob.glob("/tmp/audacity_script_pipe*") + glob.glob("/tmp/cuw_audacity*"):
    os.remove(p)
shutil.rmtree("/var/tmp/audacity-user", ignore_errors=True)
cfg = os.path.expanduser("~/.config/audacity/audacity.cfg")
txt = open(cfg).read()
open(cfg, "w").write(re.sub(r"\[ActiveProjects\]\n(?:[^\[\n][^\n]*\n)*", "", txt))
shutil.rmtree("/home/user/Documents", ignore_errors=True)
os.makedirs("/home/user/Documents/exports")
print("clean")
'''
LAUNCH = r'''
import subprocess, time, os
argv = %r
subprocess.Popen(argv, env=dict(os.environ, DISPLAY=":0"), stdout=open("/tmp/aud.log", "ab"),
                 stderr=subprocess.STDOUT, start_new_session=True)
t0 = time.time()
ok = False
while time.time() - t0 < 40:
    out = subprocess.run("ls /tmp/audacity_script_pipe.from.1000 2>/dev/null; wmctrl -lx | grep -i audacity",
                         shell=True, stdout=subprocess.PIPE, universal_newlines=True).stdout
    if "pipe" in out and "starting" not in out and "audacity.Audacity" in out:
        ok = True
        break
    time.sleep(0.25)
time.sleep(1.5)
subprocess.run("wmctrl -r Audacity -b add,maximized_vert,maximized_horz", shell=True)
time.sleep(0.5)
print("ready" if ok else "not ready", round(time.time() - t0, 1))
'''


class VM(object):
    """The slot's OSWorld server, app_ops uploaded once."""

    def __init__(self, slot):
        sys.path.insert(0, str(WORLD / "src" / "vm" / "setup"))
        from vmclient import VMClient, slot_url
        from executor import tar_dirs
        self.c = VMClient(slot_url(slot))
        self.c.upload_bytes(tar_dirs([(WORLD / "src" / "vm" / "app_ops", "cuw_app_ops")]), "/tmp/cuw/cuw_app_ops.tgz")
        self.c.sh_ok("mkdir -p /home/user/.cuw && rm -rf /home/user/.cuw/cuw_app_ops && "
                     "tar xzf /tmp/cuw/cuw_app_ops.tgz -C /home/user/.cuw")

    def op(self, op, args, timeout=60.0):
        req = json.dumps({"op": op, "args": args, "lock_wait_s": 10})
        code = ("import sys; sys.path.insert(0, '/home/user/.cuw'); from cuw_app_ops import core; "
                "print(core.run(%r))" % req)
        out = self.c.run_python(code, timeout=timeout).get("output") or ""
        for line in reversed(out.strip().splitlines()):
            if line.strip().startswith("{"):
                return json.loads(line)
        return {"ok": False, "status": "noreply", "raw": out[-500:]}

    def py(self, code, timeout=90.0):
        return (self.c.run_python(code, timeout=timeout).get("output") or "").strip()


@pytest.fixture(scope="module")
def vm():
    return VM(SLOT)


def task_json(folder):
    return json.loads((TASKS / folder / "task.json").read_text(encoding="utf-8"))


def start(vm, t):
    """The task's start: a clean Audacity, its files uploaded, its launch (DeskCraft's /usr/bin/audacity is the VM's
 /usr/local/bin/audacity)."""
    assert vm.py(RESTART).endswith("clean")
    launch = None
    for c in t["config"]:
        if c["type"] in ("upload_file", "download"):
            for f in c["parameters"]["files"]:
                vm.c.upload(str(DESKCRAFT / f["local_path"]), f["path"])
        elif c["type"] == "launch":
            launch = list(c["parameters"]["command"])
    assert launch, "no launch step"
    launch[0] = "audacity"
    out = vm.py(LAUNCH % (launch,))
    assert out.startswith("ready"), out


def load_evaluator(folder):
    spec = importlib.util.spec_from_file_location("deskcraft_eval_%s" % abs(hash(folder)),
                                                  str(TASKS / folder / "evaluator.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def score(vm, t, folder, tmp):
    """Each check function on its fetched result, as DeskCraft calls it: func(result, rules) or func(result)."""
    ev = t["evaluator"]
    funcs = ev["func"] if isinstance(ev["func"], list) else [ev["func"]]
    res = ev["result"] if isinstance(ev["result"], list) else [ev["result"]]
    exp = ev.get("expected")
    exp = exp if isinstance(exp, list) else [exp] * len(funcs)
    m = load_evaluator(folder)
    out = []
    for i, func in enumerate(funcs):
        r = res[i] if i < len(res) else res[0]
        local = os.path.join(tmp, "%d_%s" % (i, os.path.basename(r["path"])))
        try:
            data = vm.c.fetch_file(r["path"])
            with open(local, "wb") as f:
                f.write(data)
        except Exception:
            local = None
        e = exp[i] if i < len(exp) else None
        rules = e.get("rules") if isinstance(e, dict) else None
        try:
            if local is None:
                s, err = 0.0, "no file %s" % r["path"]
            else:
                s = float(getattr(m, func)(local, rules) if rules is not None else getattr(m, func)(local))
                err = None
        except Exception as x:  # a checker that cannot run scores 0, as in DeskCraft
            s, err = 0.0, "%s: %s" % (type(x).__name__, x)
        out.append({"func": func, "path": r["path"], "score": s, "error": err,
                    "audio": r["path"].lower().endswith(".wav")})
    return out, ev.get("conj", "and")



def record(key, entry):
    os.makedirs(RUNS, exist_ok=True)
    p = os.path.join(RUNS, "audacity.json")
    data = json.load(open(p)) if os.path.isfile(p) else {}
    data[key] = entry
    with open(p, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)


@pytest.mark.parametrize("task", SOLVABLE, ids=[t["id"] for t in SOLVABLE])
def test_audacity_oracle_passes_deskcraft_checker(vm, task, tmp_path):
    t = task_json(task["deskcraft_folder"])
    start(vm, t)
    receipts = []
    for s in task["oracle"]:
        rep = vm.op(s["tool"].replace("audacity_", "audacity.", 1), s["args"])
        receipts.append("%s -> %s" % (s["tool"], json.dumps(rep.get("receipt") or rep.get("error"))[:200]))
        assert rep.get("ok"), receipts[-1]
    scores, conj = score(vm, t, task["deskcraft_folder"], str(tmp_path))
    vals = [x["score"] for x in scores]
    final = min(vals) if conj == "and" else max(vals)
    audio = [x["score"] for x in scores if x["audio"]]
    defects = set(task.get("checker_defects") or [])
    audio_ok = [x["score"] for x in scores if x["audio"] and x["func"] not in defects]
    entry = {"score": final, "scores": scores,
             "audio_score": min(audio) if audio else None,
             "audio_score_without_defects": min(audio_ok) if audio_ok else None,
             "ran": time.strftime("%Y-%m-%d %H:%M"),
             "env": "B08 VM slot %d (%s: Audacity 3.7.8, GNOME, 1920x1080), DeskCraft's own evaluator.py" % (SLOT, os.environ.get("CUW_B08_DISK", "cuw")),
             "details": " | ".join(receipts)}
    record(task["id"], entry)
    assert not audio_ok or min(audio_ok) == 1.0, (scores, receipts)
