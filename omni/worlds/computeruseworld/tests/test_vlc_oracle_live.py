# live replay of the vlc coverage oracles on VM, scored by OSWorld's own checkers (opt in: CUW_B08_LIVE=1)
"""data/apps/coverage_vlc.json, replayed: each solvable OSWorld VLC task starts from its own files and launch on a
ComputerUseWorld VM (slot CUW_B08_SLOT, default 27, booted with scripts/vm_up.sh), its oracle runs through app_ops,
the result is fetched as OSWorld's getter fetches it, and OSWorld's metric scores it in OSWorld's venv.

 CUW_B08_LIVE=1 $PY -m pytest../worlds/computeruseworld/tests/test_vlc_oracle_live.py -q -p no:cacheprovider

Needs the task files in CUW_B08_OSWORLD (default var/cuw/b08/osworld/<task id>/, the
downloads of each task's config and expected files). Results go to CUW_B08_RUNS/vlc.json for the coverage file.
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
COV = json.loads((WORLD / "data" / "apps" / "coverage_vlc.json").read_text(encoding="utf-8"))
SOLVABLE = [t for t in COV["tasks"] if t["status"] == "solvable"]

pytestmark = pytest.mark.skipif(not LIVE, reason="live VM replay: set CUW_B08_LIVE=1")

SCORE = r'''
import importlib.util, json, sys
sys.path.insert(0, %r)
spec = importlib.util.spec_from_file_location("m", %r)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
calls = json.loads(sys.argv[1]); out = []
for func, args, opts in calls:
    try:
        out.append(0.0 if any(a is None for a in args) else float(getattr(m, func)(*args, **(opts or {}))))
    except Exception as e:  # a missing or unreadable result scores 0, as in OSWorld
        sys.stderr.write(func + ": " + str(e) + "\n"); out.append(0.0)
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
    v = VM(SLOT)
    # keep the image's own vlcrc once, and put it back before every task
    v.sh("[ -f /home/user/.cuw/vlcrc.pristine ] || cp /home/user/.config/vlc/vlcrc /home/user/.cuw/vlcrc.pristine")
    return v


def task_json(tid):
    return json.loads((OSW / "evaluation_examples" / "examples" / "vlc" / ("%s.json" % tid)).read_text())


def local(tid, name):
    d = glob.glob(os.path.join(FILES, tid))
    assert d, "no downloaded files for %s in %s" % (tid, FILES)
    p = os.path.join(d[0], name)
    assert os.path.isfile(p), p
    return p


def http_status(timeout=30.0):
    """status.xml from VLC's web interface through the slot's published port, as OSWorld's getter reads it."""
    import base64
    import urllib.request
    url = "http://127.0.0.1:%d/requests/status.xml" % (18200 + SLOT)
    auth = base64.b64encode(b":password").decode()
    deadline = time.time() + timeout
    while True:
        try:
            req = urllib.request.Request(url, headers={"Authorization": "Basic " + auth})
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.read()
        except Exception:
            if time.time() > deadline:
                return None
            time.sleep(1)


def start(vm, t):
    """The task's start: VLC closed, its vlcrc as in the image, the Desktop emptied, its files uploaded, its vlcrc
 set-up step (the GUI clicks are left out), its launch."""
    vm.sh("pkill -x vlc; sleep 1.5; cp /home/user/.cuw/vlcrc.pristine /home/user/.config/vlc/vlcrc; "
          "rm -rf /home/user/Desktop/* /home/user/Pictures/vlcsnap-*")
    launch = None
    for c in t["config"]:
        if c["type"] == "download":
            for f in c["parameters"]["files"]:
                vm.c.upload(local(t["id"], os.path.basename(f["path"])), f["path"])
        elif c["type"] == "execute" and "vlcrc" in json.dumps(c["parameters"]["command"]):
            cmd = c["parameters"]["command"]
            vm.c.execute(cmd, shell=isinstance(cmd, str))
        elif c["type"] == "launch":
            launch = c["parameters"]["command"]
    vm.c.launch(launch, shell=isinstance(launch, str))
    assert http_status() is not None, "VLC's web interface did not answer"
    time.sleep(2)
    if "--play-and-pause" in json.dumps(launch):  # the scene the user means is the paused one
        deadline = time.time() + 15
        while time.time() < deadline and b"<state>paused</state>" not in (http_status(5) or b""):
            time.sleep(0.5)


def postconfig(vm, t):
    for c in t["evaluator"].get("postconfig") or []:
        if c["type"] == "launch":
            cmd = c["parameters"]["command"]
            if cmd == ["pkill", "vlc"]:
                vm.sh("pkill -x vlc; sleep 2")
            else:
                vm.c.launch(cmd, shell=isinstance(cmd, str))
                time.sleep(3)


def getter(vm, r, tmp):
    if r is None:
        return None
    k = r["type"]
    if k == "vlc_config":
        dst = os.path.join(tmp, r["dest"])
        with open(dst, "wb") as f:
            f.write(vm.c.fetch_file("/home/user/.config/vlc/vlcrc"))
        return dst
    if k == "vlc_playing_info":
        dst = os.path.join(tmp, r["dest"])
        data = http_status(10)
        if data is None:
            return None
        with open(dst, "wb") as f:
            f.write(data)
        return dst
    if k == "vm_file":
        dst = os.path.join(tmp, os.path.basename(r["path"]) + "." + r["dest"])
        try:
            data = vm.c.fetch_file(r["path"])
        except Exception:
            return None
        with open(dst, "wb") as f:
            f.write(data)
        return dst
    if k == "vm_screen_size":
        return vm.c.post_json("/screen_size", {}).json()
    if k == "vm_window_size":
        import requests
        return requests.post(vm.c.base_url + "/window_size", data={"app_class_name": r["app_class_name"]}, timeout=10).json()
    if k == "cloud_file":
        return local(t_id[0], "expected__" + r["dest"])
    if k == "rule":
        return r["rules"]
    raise AssertionError("getter %s not handled" % k)


t_id = [None]


def record(domain, tid, entry):
    os.makedirs(RUNS, exist_ok=True)
    p = os.path.join(RUNS, "%s.json" % domain)
    data = json.load(open(p)) if os.path.isfile(p) else {}
    data[tid] = entry
    with open(p, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)


@pytest.mark.parametrize("task", SOLVABLE, ids=[t["id"][:8] for t in SOLVABLE])
def test_vlc_oracle_passes_osworld_checker(vm, task, tmp_path):
    t = task_json(task["id"])
    t_id[0] = t["id"]
    start(vm, t)
    receipts = []
    for s in task["oracle"]:
        rep = vm.op(s["tool"].replace("vlc_", "vlc.", 1), s["args"])
        if rep.get("ok") and isinstance((rep.get("detail") or {}).get("poll"), dict):  # a job: wait for it
            poll = rep["detail"]["poll"]
            for _ in range(300):
                st = vm.op(poll["op"], poll["args"])["receipt"]
                if st.get("state") != "running":
                    break
                time.sleep(1)
            assert st.get("state") == "completed", st
        receipts.append("%s -> %s" % (s["tool"], json.dumps(rep.get("receipt") or rep.get("error"))[:200]))
        assert rep.get("ok"), receipts[-1]
    postconfig(vm, t)
    ev = t["evaluator"]
    res = ev["result"] if isinstance(ev["result"], list) else [ev["result"]]
    exp = ev.get("expected")
    exp = exp if isinstance(exp, list) else [exp]
    results = [getter(vm, r, str(tmp_path)) for r in res]
    exps = [getter(vm, e, str(tmp_path)) for e in exp]
    funcs = ev["func"] if isinstance(ev["func"], list) else [ev["func"]]
    opts = ev.get("options") or {}
    opts = opts if isinstance(opts, list) else [opts] * len(funcs)
    calls = [(f, [results[i]] + ([exps[i]] if exps[i] is not None else []), opts[i] if i < len(opts) else {})
             for i, f in enumerate(funcs)]
    scores = score("vlc", calls)
    final = min(scores) if ev.get("conj", "and") == "and" else max(scores)
    record("vlc", task["id"], {"score": final, "scores": scores, "ran": time.strftime("%Y-%m-%d %H:%M"),
                               "env": "B08 VM slot %d (%s: VLC 3.0.16 with OSWorld's vlcrc, GNOME, 1920x1080)" % (SLOT, DISK),
                               "details": " | ".join(receipts)})
    # a checker that returns a similarity (compare_images, compare_audios) has no pass mark: 0.9 or more passes
    similar = set(funcs) <= {"compare_images", "compare_audios"}
    assert final == 1.0 or (similar and final >= 0.9), (scores, receipts)
