# live replay of the gimp coverage oracles on VM, scored by OSWorld's own checkers (opt in: CUW_B08_LIVE=1)
"""data/apps/coverage_gimp.json, replayed: each solvable OSWorld GIMP task starts from its own files and launch on a
ComputerUseWorld VM (slot CUW_B08_SLOT, default 27, booted with scripts/vm_up.sh), its oracle runs through app_ops,
the result is fetched as OSWorld's getter fetches it, and OSWorld's metric scores it in OSWorld's venv.

 CUW_B08_LIVE=1 $PY -m pytest../worlds/computeruseworld/tests/test_gimp_oracle_live.py -q -p no:cacheprovider

Needs the task files in CUW_B08_OSWORLD (default var/cuw/b08/osworld/<task id>/, the
downloads of each task's config and expected files). Results go to CUW_B08_RUNS/gimp.json for the coverage file.
"""
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

WORLD = Path(__file__).resolve().parents[1]
LIVE = os.environ.get("CUW_B08_LIVE") == "1"
SLOT = int(os.environ.get("CUW_B08_SLOT", "27"))
DISK = os.environ.get("CUW_B08_DISK", "cuw")  # the disk the slot boots, for the record
FILES = os.environ.get("CUW_B08_OSWORLD", "var/cuw/b08/osworld")
RUNS = os.environ.get("CUW_B08_RUNS", "var/cuw/b08/coverage_runs")
OSW = Path(os.environ.get("CUW_OSWORLD_DIR", str(WORLD.parents[1] / "harness" / "third_party" / "OSWorld")))
OSW_PY = os.environ.get("CUW_OSWORLD_PY", "var/envs/osworld-calc/bin/python")
COV = json.loads((WORLD / "data" / "apps" / "coverage_gimp.json").read_text(encoding="utf-8"))
SOLVABLE = [t for t in COV["tasks"] if t["status"] == "solvable"]
BLIND = [t for t in COV["tasks"] if t["status"] == "checker_blind"]

pytestmark = pytest.mark.skipif(not LIVE, reason="live VM replay: set CUW_B08_LIVE=1")

SCORE = r'''
import importlib.util, json, sys
sys.path.insert(0, %r)
spec = importlib.util.spec_from_file_location("m", %r)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
calls = json.loads(sys.argv[1]); out = []
for func, args, opts in calls:
    out.append(float(getattr(m, func)(*args, **(opts or {}))))
print(json.dumps(out))
'''


def score(domain, calls):
    """[(func, [args], options)] -> [scores], each by OSWorld's metric function, in OSWorld's venv."""
    code = SCORE % (str(OSW), str(OSW / "desktop_env" / "evaluators" / "metrics" / ("%s.py" % domain)))
    p = subprocess.run([OSW_PY, "-s", "-c", code, json.dumps(calls)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, env=dict(os.environ, PYTHONNOUSERSITE="1"), timeout=600)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(p.stdout.strip().splitlines()[-1])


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

    def op(self, op, args, timeout=35.0):
        req = json.dumps({"op": op, "args": args, "lock_wait_s": 10})
        code = ("import sys; sys.path.insert(0, '/home/user/.cuw'); from cuw_app_ops import core; "
                "print(core.run(%r))" % req)
        out = self.c.run_python(code, timeout=timeout).get("output") or ""
        for line in reversed(out.strip().splitlines()):
            if line.strip().startswith("{"):
                return json.loads(line)
        return {"ok": False, "status": "noreply", "raw": out[-500:]}

    def sh(self, script, timeout=130.0):
        r = self.c.sh(script, timeout=timeout)
        return (r.get("output") or "") + (r.get("error") or "")


@pytest.fixture(scope="module")
def vm():
    return VM(SLOT)


def task_json(tid):
    return json.loads((OSW / "evaluation_examples" / "examples" / "gimp" / ("%s.json" % tid)).read_text())


def local(tid, name):
    d = glob.glob(os.path.join(FILES, tid))
    assert d, "no downloaded files for %s in %s" % (tid, FILES)
    p = os.path.join(d[0], name)
    assert os.path.isfile(p), p
    return p


def start(vm, t):
    """The task's start: GIMP closed, the Desktop emptied, its files uploaded, its launch, the window maximized."""
    # a killed GIMP keeps backups of unsaved images and opens "Image Recovery" on its next start: remove them
    vm.sh("pkill -x gimp-2.10; pkill -x gimp; sleep 2; rm -rf /home/user/.config/GIMP/2.10/backups/*; "
          "rm -rf /home/user/Desktop/*")
    launch = None
    for c in t["config"]:
        if c["type"] == "download":
            for f in c["parameters"]["files"]:
                vm.c.upload(local(t["id"], os.path.basename(f["path"])), f["path"])
        elif c["type"] == "launch":
            launch = c["parameters"]["command"]
    assert launch, "no launch step"
    vm.c.launch(launch, shell=isinstance(launch, str))
    deadline = time.time() + 90
    while time.time() < deadline:
        # an image with its own colour profile (06ca5602's computer.png) opens GIMP's "Convert to RGB Working
        # Space?" question before the image loads; close it as its title bar's close button does (the image is kept
        # as it is), as the person at the desk would answer it. the owner is asked to seed (color-profile-policy keep).
        vm.sh("wmctrl -c 'Convert to RGB Working Space?'")
        snap = vm.op("gimp.snapshot", {})
        if snap.get("ok") and (snap["receipt"].get("images") or []):
            break
        time.sleep(2)
    else:
        pytest.fail("GIMP did not open %s" % launch)
    vm.sh("wmctrl -r 'GIMP' -b add,maximized_vert,maximized_horz")
    time.sleep(1)


def fetch(vm, t, tmp):
    """OSWorld's getters for this task's result: vm_file (fetched) or vm_command_line (run)."""
    res = t["evaluator"]["result"]
    out = []
    for r in (res if isinstance(res, list) else [res]):
        if r["type"] == "vm_file":
            dst = os.path.join(tmp, r["dest"])
            try:
                with open(dst, "wb") as f:
                    f.write(vm.c.fetch_file(r["path"]))
            except Exception:
                dst = None
            out.append(dst)
        elif r["type"] == "gimp_config_file":  # OSWorld's getter: ~/.config/GIMP/2.10/<file_name>
            dst = os.path.join(tmp, r["dest"])
            try:
                with open(dst, "wb") as f:
                    f.write(vm.c.fetch_file("/home/user/.config/GIMP/2.10/" + r["file_name"]))
            except Exception:
                dst = None
            out.append(dst)
        elif r["type"] == "vm_command_line":
            out.append(vm.sh(r["command"]))
        else:
            raise AssertionError("getter %s not handled" % r["type"])
    return out


def expected(t):
    exp = t["evaluator"].get("expected")
    out = []
    for e in (exp if isinstance(exp, list) else [exp]):
        if e is None:
            out.append(None)
        elif e["type"] == "cloud_file":
            out.append(local(t["id"], "expected__" + e["dest"]))
        elif e["type"] == "rule":
            out.append(e["rules"])
        else:
            raise AssertionError("expected %s not handled" % e["type"])
    return out


def record(domain, tid, entry):
    os.makedirs(RUNS, exist_ok=True)
    p = os.path.join(RUNS, "%s.json" % domain)
    data = json.load(open(p)) if os.path.isfile(p) else {}
    data[tid] = entry
    with open(p, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)


@pytest.mark.parametrize("task", SOLVABLE, ids=[t["id"][:8] for t in SOLVABLE])
def test_gimp_oracle_passes_osworld_checker(vm, task, tmp_path):
    t = task_json(task["id"])
    start(vm, t)
    receipts = []
    for s in task["oracle"]:
        rep = vm.op(s["tool"].replace("gimp_", "gimp.", 1), s["args"])
        receipts.append("%s -> %s" % (s["tool"], json.dumps(rep.get("receipt") or rep.get("error"))[:200]))
        assert rep.get("ok"), receipts[-1]
    results = fetch(vm, t, str(tmp_path))
    exps = expected(t)
    funcs = t["evaluator"]["func"]
    funcs = funcs if isinstance(funcs, list) else [funcs]
    opts = t["evaluator"].get("options") or {}
    opts = opts if isinstance(opts, list) else [opts] * len(funcs)
    calls = []
    for i, func in enumerate(funcs):
        args = [results[i] if i < len(results) else results[0]]
        e = exps[i] if i < len(exps) else exps[0]
        if e is not None:
            args.append(e)
        calls.append((func, args, opts[i] if i < len(opts) else {}))
    scores = score("gimp", calls)
    final = min(scores) if t["evaluator"].get("conj", "and") == "and" else max(scores)
    record("gimp", task["id"], {"score": final, "scores": scores, "ran": time.strftime("%Y-%m-%d %H:%M"),
                                "env": "B08 VM slot %d (%s: GIMP 2.10.30, GNOME, 1920x1080)" % (SLOT, DISK),
                                "details": " | ".join(receipts)})
    # a checker that returns a similarity (compare_images, compare_audios) has no pass mark: 0.9 or more passes
    similar = set(funcs) <= {"compare_images", "compare_audios"}
    assert final == 1.0 or (similar and final >= 0.9), (scores, receipts)


def _score_task(vm, t, tmp):
    """OSWorld's post-config steps of the task (execute and sleep, as OSWorld runs them), then its checker."""
    for c in t["evaluator"].get("postconfig") or []:
        if c["type"] == "execute":
            cmd = c["parameters"]["command"]
            vm.c.execute(cmd, shell=isinstance(cmd, str), timeout=60)
        elif c["type"] == "sleep":
            time.sleep(float(c["parameters"]["seconds"]))
    time.sleep(3)
    results = fetch(vm, t, tmp)
    exps = expected(t)
    return score("gimp", [(t["evaluator"]["func"], [results[0], exps[0]], t["evaluator"].get("options") or {})])


@pytest.mark.parametrize("task", BLIND, ids=[t["id"][:8] for t in BLIND])
def test_gimp_checker_blind_task_is_done_on_screen(vm, task, tmp_path):
    """A checker_blind task (b148e375, a new layer named Square): the oracle does what is asked, which GIMP's own layer
 list shows; OSWorld's checker, after its own post-config (Ctrl+Q), is recorded for the coverage file, not asserted."""
    t = task_json(task["id"])
    start(vm, t)
    receipts = []
    for s in task["oracle"]:
        rep = vm.op(s["tool"].replace("gimp_", "gimp.", 1), s["args"])
        receipts.append("%s -> %s" % (s["tool"], json.dumps(rep.get("receipt") or rep.get("error"))[:200]))
        assert rep.get("ok"), receipts[-1]
    snap = vm.op("gimp.snapshot", {})["receipt"]
    names = [l["name"] for i in snap["images"] for l in i["layers"]]
    want = [s["args"]["layer"] for s in task["oracle"] if s["args"].get("action") == "new"]
    assert want and all(w in names for w in want), names
    scores = _score_task(vm, t, str(tmp_path))
    record("gimp", task["id"], {"score": min(scores), "scores": scores, "ran": time.strftime("%Y-%m-%d %H:%M"),
                                "env": "B08 VM slot %d (%s: GIMP 2.10.30, GNOME, 1920x1080)" % (SLOT, DISK),
                                "on_screen": {"layers": names,  # GIMP's title ends in an en dash: house style keeps a hyphen
                                              "window": (snap.get("window") or "").replace("\u2013", "-")},
                                "details": " | ".join(receipts)})
