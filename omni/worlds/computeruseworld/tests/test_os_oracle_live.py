# live replay of the os coverage oracles (data/apps/coverage_os.json) in throwaway containers, scored by OSWorld's own checkers; opt in with CUW_B06_LIVE=1
"""Live oracle replay. Skipped unless CUW_B06_LIVE=1.

Plain version: for each OSWorld task the os (or vscode) tools claim to solve, start a clean container,
build the task's start state the way OSWorld does, run the oracle's tool calls through the backend ops,
then fetch the result the way OSWorld's getters do and score it with OSWorld's own metric function.

Needs: the private docker daemon (DOCKER_HOST=unix:///var/run/docker.sock), the image
cuw/b06-ide (ubuntu 22.04, Xvfb, VS Code .deb, GNOME Terminal, tmux, openbox; Dockerfile in
var/cuw/b06/docker), OSWorld's file cache at var/cuw/osworld_files,
and the osworld-calc venv for the metric functions. Containers are named cuw-b06-live-<n>, labelled cuw=1,
and removed after each task. Results go to var/cuw/b06/live_results/<app>.json.
This file also holds the engine that test_vscode_oracle_live.py imports.

The same replay runs on ComputerUseWorld VM (the real target: VS Code 1.85.1, GNOME Shell, GNOME Terminal
without tmux) with CUW_B06_TARGET=vm and CUW_B06_VM_SLOT=<slot>: each task gets a fresh VM (scripts/vm_up.sh
--fresh), requests go through core.run in /run_python as a call does, the VM's own settings are kept, and the
terminal getter is the OSWorld server's /terminal. Results go to live_results/<app>_vm.json.
"""
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time

import pytest

WORLD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_OPS = os.path.join(WORLD, "src", "vm", "app_ops")
FD = os.path.dirname(os.path.dirname(WORLD))
OSWORLD = os.path.join(FD, "harness", "third_party", "OSWorld")
CUW = "var/cuw"
CACHE = os.path.join(CUW, "osworld_files")
CACHE_B06 = os.path.join(CUW, "b06", "osworld_files")  # fixtures B06 fetched from OSWorld's file cache (same paths)
SHARE = os.path.join(CUW, "b06", "share")
RESULTS = os.path.join(CUW, "b06", "live_results")
OSW_PY = "var/envs/osworld-calc/bin/python"
DOCKER_HOST = "unix:///var/run/docker.sock"
IMAGE = os.environ.get("CUW_B06_IMAGE", "cuw/b06-ide:loop1b")
LIVE = os.environ.get("CUW_B06_LIVE") == "1"
TARGET = os.environ.get("CUW_B06_TARGET", "container")  # container | vm
VM_SLOT = os.environ.get("CUW_B06_VM_SLOT")
VM_ENV_NOTE = "%s VM (B09; Ubuntu 22.04, GNOME Shell 42.9, VS Code 1.85.1, GNOME Terminal typed with xdotool)"
PASSWORD = "password"  # the container user's sudo password, as OSWorld's {CLIENT_PASSWORD}
ENV_NOTE = "cuw/b06-ide (ubuntu 22.04, Xvfb, VS Code 1.142 .deb, GNOME Terminal + tmux, openbox)"
VSCODE_SETTINGS = {"security.workspace.trust.enabled": False, "telemetry.telemetryLevel": "off",
                   "update.mode": "none", "workbench.startupEditor": "none", "extensions.autoCheckUpdates": False,
                   "workbench.tips.enabled": False, "chat.disableAIFeatures": True}
# tasks the test container cannot host (reason recorded instead of a score)
ENV_UNSUPPORTED = {"b6781586": "no systemd, so no timedatectl, in the test container"}

_RUNNER = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from desktop_env.evaluators import metrics
spec = json.load(open(sys.argv[2]))
f = getattr(metrics, spec["func"])
if spec["has_expected"]:
    s = f(spec["result"], spec["expected"], **spec["options"])
else:
    s = f(spec["result"], **spec["options"])
print("SCORE", json.dumps(float(s)))
'''


def docker(args, timeout=120, check=False, input_text=None):
    env = dict(os.environ, DOCKER_HOST=DOCKER_HOST)
    p = subprocess.run(["docker"] + args, capture_output=True, text=True, timeout=timeout, env=env, input=input_text)
    if check and p.returncode != 0:
        raise RuntimeError("docker %s: %s" % (" ".join(args[:3]), p.stderr.strip()[-400:]))
    return p


class Box:
    """One throwaway desktop container."""
    seq = 0

    def __init__(self, tag):
        Box.seq += 1
        self.name = "cuw-b06-live-%s-%d" % (tag, Box.seq)
        docker(["rm", "-f", self.name])
        docker(["run", "-d", "--name", self.name, "--label", "cuw=1", "--shm-size=1g",
                "--tmpfs", "/run/user/1000:uid=1000,gid=1000,mode=700",
                "-v", "%s:/share:ro" % SHARE, "-v", "%s:/app_ops:ro" % APP_OPS, "-v", "%s:/cache:ro" % CACHE,
                IMAGE, "/share/start_desktop.sh"], check=True)
        for _ in range(60):
            if "started" in docker(["logs", self.name]).stdout:
                break
            time.sleep(0.3)
        env_text = self.sh_raw("cat /home/user/.desktop_env").stdout
        self.env = {}
        for line in env_text.splitlines():
            k, v = line.replace("export ", "").split("=", 1)
            self.env[k] = v.strip("'")

    def sh_raw(self, cmd, timeout=120, user="user"):
        return docker(["exec", "-u", user, "-w", "/home/user", self.name, "bash", "-c", cmd], timeout=timeout)

    def _envargs(self):
        out = []
        for k, v in self.env.items():
            out += ["-e", "%s=%s" % (k, v)]
        # Docker has no SUID sandbox for Electron: the code CLI must pass --no-sandbox (the VM does not need it)
        return out + ["-e", "HOME=/home/user", "-e", "CUW_CODE_ARGS=--no-sandbox"]

    def run(self, command, shell, timeout=120):
        """As OSWorld's /execute: a string with shell=True runs in a shell; a list runs as argv."""
        if shell or isinstance(command, str):
            argv = ["bash", "-c", command if isinstance(command, str) else " ".join(command)]
        else:
            argv = ["/home/user/" + a[2:] if a.startswith("~/") else a for a in command]
        return docker(["exec", "-u", "user", "-w", "/home/user"] + self._envargs() + [self.name] + argv,
                      timeout=timeout)

    def spawn(self, argv):
        cmd = "cd /home/user; setsid nohup %s >/tmp/spawn.log 2>&1 &" % " ".join(shlex.quote(a) for a in argv)
        docker(["exec", "-u", "user"] + self._envargs() + [self.name, "bash", "-c", cmd])

    def op(self, op, args, timeout=90):
        code = ("import sys, json; sys.path.insert(0, '/app_ops'); import vscode, os_desktop; t = {}; "
                "vscode.register(t); os_desktop.register(t); req = json.loads(sys.argv[1]); "
                "mod = vscode if req['op'].startswith('vscode.') else os_desktop; print(mod.run(req))")
        p = docker(["exec", "-u", "user", "-w", "/home/user"] + self._envargs() + [self.name, "python3", "-c", code,
                                                                                    json.dumps({"op": op, "args": args})],
                   timeout=timeout)
        try:
            return json.loads(p.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"status": "error", "error": {"code": "crash", "message": (p.stderr or p.stdout)[-600:]}}

    def put(self, host_path, path):
        docker(["cp", host_path, "%s:%s" % (self.name, path)], check=True)
        docker(["exec", "-u", "root", self.name, "chown", "user:user", path])

    def get(self, path, host_path):
        return docker(["cp", "%s:%s" % (self.name, path), host_path]).returncode == 0

    def close(self):
        if os.environ.get("CUW_B06_KEEP") != "1":
            docker(["rm", "-f", self.name])


class _Ran(object):
    def __init__(self, stdout, stderr, returncode):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


class VMBox(object):
    """One fresh ComputerUseWorld VM, with Box's interface; requests go through core.run."""
    is_vm = True

    def __init__(self, tag):
        import sys
        sys.path.insert(0, os.path.join(WORLD, "src", "vm", "setup"))
        from vmclient import VMClient, slot_url  # noqa: E402
        from executor import tar_dirs  # noqa: E402
        from pathlib import Path
        self.name = "cuw-vm-%s (%s)" % (VM_SLOT, tag)
        if os.environ.get("CUW_B06_VM_FRESH", "1") == "1":
            p = subprocess.run([os.path.join(WORLD, "scripts", "vm_up.sh"), str(VM_SLOT), "--owner", "b06", "--fresh"],
                               capture_output=True, text=True, timeout=400,
                               env=dict(os.environ, DOCKER_HOST=DOCKER_HOST))
            if p.returncode != 0:
                raise RuntimeError("vm_up failed: %s" % (p.stderr or p.stdout)[-400:])
        self.c = VMClient(slot_url(int(VM_SLOT)))
        disk = subprocess.run(["docker", "inspect", "-f", '{{index .Config.Labels "cuw.disk"}}',
                               "cuw-vm-%s" % VM_SLOT], capture_output=True, text=True,
                              env=dict(os.environ, DOCKER_HOST=DOCKER_HOST)).stdout.strip()
        self.env_note = VM_ENV_NOTE % (disk.replace(".qcow2", "") or "cuw")
        self.c.upload_bytes(tar_dirs([(Path(APP_OPS), "cuw_app_ops")]), "/tmp/cuw/cuw_app_ops.tgz")
        self.run("mkdir -p /home/user/.cuw && rm -rf /home/user/.cuw/cuw_app_ops && "
                 "tar xzf /tmp/cuw/cuw_app_ops.tgz -C /home/user/.cuw", True)

    def run(self, command, shell, timeout=120):
        if shell or isinstance(command, str):
            text = command if isinstance(command, str) else " ".join(command)
            d = self.c.execute("export DISPLAY=:0; " + text, shell=True, timeout=timeout + 10)
        else:
            argv = ["/home/user/" + a[2:] if a.startswith("~/") else a for a in command]
            if argv and argv[0] in ("xdotool", "wmctrl", "python3"):
                argv = ["env", "DISPLAY=:0"] + argv
            d = self.c.execute(argv, shell=False, timeout=timeout + 10)
        rc = d.get("returncode")
        return _Ran(d.get("output") or "", d.get("error") or "", 1 if rc is None else rc)

    def spawn(self, argv):
        self.c.launch(" ".join(shlex.quote(a) for a in argv), shell=True)

    def op(self, op, args, timeout=90):
        req = json.dumps({"op": op, "args": args, "lock_wait_s": 10})
        code = ("import sys; sys.path.insert(0, '/home/user/.cuw'); from cuw_app_ops import core; "
                "print(core.run(%r))" % req)
        out = self.c.run_python(code, timeout=40).get("output") or ""
        for line in reversed(out.strip().splitlines()):
            try:
                r = json.loads(line)
                break
            except ValueError:
                continue
        else:
            return {"status": "error", "error": {"code": "crash", "message": out[-600:]}}
        rec = r.get("receipt") or {}
        status = "error" if not r.get("ok") else ("running" if rec.get("state") == "running" else "ok")
        return {"status": status, "receipt": r.get("receipt"), "error": r.get("error"), "detail": r.get("detail")}

    def put(self, host_path, path):
        self.c.upload(host_path, path)

    def get(self, path, host_path):
        try:
            data = self.c.fetch_file(path)
        except Exception:  # noqa: BLE001 - a missing file is a missing result
            return False
        with open(host_path, "wb") as f:
            f.write(data)
        return True

    def terminal_output(self):
        try:
            return self.c.get("/terminal", timeout=20).json().get("output")
        except Exception:  # noqa: BLE001
            return None

    def close(self):
        pass  # the next task's --fresh replaces the VM; scripts/vm_down.sh 25 --owner b06 at the end


def make_box(tag):
    return VMBox(tag) if TARGET == "vm" else Box(tag)


# ------------------------------------------------------------------ OSWorld config steps
def cache_file(task_id, url, domain):
    from urllib.parse import unquote
    parts = url.split("/")
    cands = []
    for base in dict.fromkeys([url.rsplit("/", 1)[-1], unquote(url.rsplit("/", 1)[-1])]):
        for root in (CACHE, CACHE_B06):
            cands.append(os.path.join(root, domain, task_id, base))
            for p in parts:
                if len(p) == 36 and p.count("-") == 4:
                    cands.append(os.path.join(root, domain, p, base))
                    cands.append(os.path.join(root, p, base))
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def pyautogui_to_xdotool(src):
    """The few pyautogui calls OSWorld's configs use -> xdotool commands (clicks are skipped)."""
    import re
    cmds = []
    for m in re.finditer(r"pyautogui\.(hotkey|write|press|typewrite)\(([^)]*)\)", src):
        fn, args = m.group(1), [a.strip().strip("'\"") for a in m.group(2).split(",")]
        if fn == "hotkey":
            keys = "+".join({"enter": "Return"}.get(a, a) for a in args)
            cmds.append(("hotkey", keys))
        elif fn in ("write", "typewrite"):
            cmds.append(("type", args[0]))
        elif fn == "press":
            cmds.append(("key", {"enter": "Return"}.get(args[0], args[0])))
    return cmds


def wait_window(box, pattern, timeout=30):
    for _ in range(int(timeout / 0.5)):
        out = box.run("wmctrl -l", True).stdout
        if pattern.lower() in out.lower():
            return True
        time.sleep(0.5)
    return False


def run_steps(box, steps, task_id, domain, log):
    for st in steps or []:
        t, p = st["type"], st.get("parameters", {})
        if t == "download":
            for f in p["files"]:
                src = cache_file(task_id, f["url"], domain)
                if src is None:
                    raise FixtureMissing(f["url"].rsplit("/", 1)[-1])
                dst = f["path"] if f["path"].startswith("/") else "/home/user/" + f["path"]
                box.run(["mkdir", "-p", os.path.dirname(dst)], False)
                box.put(src, dst)
        elif t in ("execute", "command"):
            cmd = p["command"]
            text = cmd if isinstance(cmd, str) else " ".join(cmd)
            if "pyautogui" in text:
                for kind, arg in pyautogui_to_xdotool(text):
                    if kind == "hotkey" and arg == "ctrl+alt+t" and not getattr(box, "is_vm", False):
                        box.spawn(["gnome-terminal"])  # GNOME's shortcut; the VM's GNOME Shell takes the real key
                        time.sleep(2.5)
                    elif kind == "hotkey":
                        box.run(["xdotool", "key", "--clearmodifiers", arg], False)
                    elif kind == "type":
                        box.run(["xdotool", "type", "--delay", "20", arg], False)
                    else:
                        box.run(["xdotool", "key", arg], False)
                    time.sleep(0.5)
                continue
            if "--install-extension" in text and ".vsix" not in text:
                log.append("skipped network step: %s" % text[:80])
                continue
            if isinstance(cmd, str):
                cmd = cmd.replace("{CLIENT_PASSWORD}", PASSWORD)
            else:
                cmd = [c.replace("{CLIENT_PASSWORD}", PASSWORD) for c in cmd]
            if "xdg-open" in text:  # in the VM the running Files app takes it and xdg-open returns; here it would block
                box.spawn(["bash", "-c", cmd if isinstance(cmd, str) else " ".join(cmd)])
                time.sleep(3)
                continue
            r = box.run(cmd, bool(p.get("shell")))
            log.append("exec rc=%d %s" % (r.returncode, text[:60]))
        elif t == "launch":
            cmd = list(p["command"])
            if cmd[0] == "code":
                if not getattr(box, "is_vm", False):
                    cmd = ["code", "--no-sandbox", "--disable-gpu", "--force-renderer-accessibility"] + cmd[1:]
                box.spawn(cmd)
                wait_window(box, "Visual Studio Code", 40)
                time.sleep(2)
                box.run("wmctrl -r 'Visual Studio Code' -b add,maximized_vert,maximized_horz", True)
                for _ in range(40):
                    if box.op("vscode.probe", {}).get("receipt", {}).get("bridge"):
                        break
                    time.sleep(0.5)
                box.run(["xdotool", "key", "Escape"], False)
            else:
                box.spawn(cmd)
                time.sleep(2)
        elif t == "activate_window":
            box.run(["wmctrl", "-a", p["window_name"]], False)
            time.sleep(0.3)
        elif t == "sleep":
            time.sleep(float(p.get("seconds", 1)))
        elif t == "open":
            box.spawn(["xdg-open", p["path"]])
            time.sleep(2)
        else:
            log.append("unhandled step %s" % t)


class FixtureMissing(Exception):
    pass


# ------------------------------------------------------------------ getters and metrics
TERMINAL_TEXT = r'''
import pyatspi
pyatspi.setTimeout(3000, 15000)
d = pyatspi.Registry.getDesktop(0)
out = None
for i in range(d.childCount):
    app = d.getChildAtIndex(i)
    if app.name != "gnome-terminal-server":
        continue
    for j in range(app.childCount):
        fr = app.getChildAtIndex(j)
        if not fr.getState().contains(pyatspi.STATE_ACTIVE):
            continue
        stack = [fr]
        while stack:
            n = stack.pop()
            if n.getRole() == pyatspi.ROLE_TERMINAL and n.getState().contains(pyatspi.STATE_FOCUSED):
                out = n.queryText().getText(0, -1).rstrip()
            stack.extend(n.getChildAtIndex(k) for k in range(n.childCount))
print(repr(out))
'''

LIST_DIR = r'''
import json, os, sys
def tree(p):
    node = {"name": os.path.basename(p), "type": "directory" if os.path.isdir(p) else "file"}
    if os.path.isdir(p):
        node["children"] = [tree(os.path.join(p, c)) for c in sorted(os.listdir(p))]
    return node
print(json.dumps(tree(sys.argv[1])))
'''


def get_value(box, g, task_id, domain, tmpdir):
    """Returns ("value", v) or ("path", host_path) as OSWorld's getter would hand to the metric."""
    t = g.get("type")
    if t == "rule":
        return g["rules"]
    if t in ("vm_file", "cloud_file") and isinstance(g.get("path"), list):  # multi: one path each, as OSWorld's
        return [get_value(box, dict(g, path=p, dest=d), task_id, domain, tmpdir)
                for p, d in zip(g["path"], g.get("dest") or [os.path.basename(x) for x in g["path"]])]
    if t == "vm_file":
        dst = os.path.join(tmpdir, g.get("dest", os.path.basename(g["path"])))
        return dst if box.get(g["path"], dst) else None
    if t == "cloud_file":
        src = cache_file(task_id, g["path"], domain)
        if src is None:
            raise FixtureMissing(g["path"].rsplit("/", 1)[-1])
        # OSWorld downloads every getter's file into one cache folder; a test-suite checker imports the result
        # files from beside its test file, so the expected file goes into the same folder as the results.
        dst = os.path.join(tmpdir, g.get("dest") or os.path.basename(src))
        if os.path.exists(dst):  # the same name as a result file: never overwrite the result
            return src
        shutil.copyfile(src, dst)
        return dst
    if t == "vm_command_line":
        return box.run(g["command"], bool(g.get("shell"))).stdout
    if t == "list_directory":
        r = box.run(["python3", "-c", LIST_DIR, g["path"]], False)
        return json.loads(r.stdout)
    if t == "vscode_config":
        box.run(["wmctrl", "-a", "Visual Studio Code"], False)
        box.op("vscode.admin_command", {"id": "eval." + g["vscode_extension_command"]})
        time.sleep(1.0)
        dst = os.path.join(tmpdir, g.get("dest", os.path.basename(g["path"])))
        if box.get(g["path"], dst):
            return dst
        # OSWorld's own fallback when the eval extension wrote nothing: the workspaceStorage scan
        dump = box.run("find /home/user/.config/Code/User/workspaceStorage -name workspace.json -exec cat {} \\; "
                       "2>/dev/null", True).stdout
        if not dump:
            return ""
        with open(dst, "w", encoding="utf-8") as f:
            f.write(dump)
        return dst
    if t == "vm_terminal_output" and getattr(box, "is_vm", False):
        return box.terminal_output()  # the OSWorld server's /terminal, as OSWorld's getter
    if t == "vm_terminal_output":
        r = box.run(["python3", "-c", TERMINAL_TEXT], False)
        import ast
        try:
            return ast.literal_eval(r.stdout.strip().splitlines()[-1])
        except (ValueError, SyntaxError, IndexError):
            return None
    raise RuntimeError("unhandled getter %s" % t)


def score_metric(func, result, expected, has_expected, options, tmpdir):
    spec = os.path.join(tmpdir, "spec_%s.json" % func)
    with open(spec, "w") as f:
        json.dump({"func": func, "result": result, "expected": expected, "has_expected": has_expected,
                   "options": options or {}}, f)
    runner = os.path.join(tmpdir, "runner.py")
    with open(runner, "w") as f:
        f.write(_RUNNER)
    p = subprocess.run([OSW_PY, "-s", runner, OSWORLD, spec], capture_output=True, text=True, timeout=120,
                       env=dict(os.environ, PYTHONNOUSERSITE="1"))
    for line in p.stdout.splitlines():
        if line.startswith("SCORE "):
            return float(json.loads(line[6:]))
    raise RuntimeError("metric %s failed: %s" % (func, (p.stderr or p.stdout)[-500:]))


def evaluate(box, ev, task_id, domain, tmpdir, log):
    run_steps(box, ev.get("postconfig"), task_id, domain, log)
    funcs = ev["func"] if isinstance(ev["func"], list) else [ev["func"]]
    results = ev["result"] if isinstance(ev["result"], list) else [ev["result"]]
    exps = ev.get("expected")
    exps = exps if isinstance(exps, list) else [exps] * len(funcs)
    opts = ev.get("options", {})
    opts = opts if isinstance(opts, list) else [opts] * len(funcs)
    scores = []
    for i, func in enumerate(funcs):
        res = get_value(box, results[i], task_id, domain, tmpdir)
        exp = get_value(box, exps[i], task_id, domain, tmpdir) if exps[i] else None
        log.append("%s result=%s" % (func, str(res)[:160]))
        scores.append(score_metric(func, res, exp, exps[i] is not None, opts[i], tmpdir))
    if ev.get("conj", "and") == "or":
        return max(scores)
    return min(scores)


# ------------------------------------------------------------------ one task
def prepare_box(box):
    if getattr(box, "is_vm", False):  # the VM's own settings stay; provisioning as the owner would run it
        box.op("os.setup", {})
        box.op("vscode.setup_bridge", {})
        return
    box.run("mkdir -p ~/Desktop ~/Documents ~/Downloads ~/Pictures ~/Music ~/Videos", True)  # as in the VM
    box.run("mkdir -p ~/.config/Code/User && echo '%s' > ~/.config/Code/User/settings.json"
            % json.dumps(VSCODE_SETTINGS), True)
    box.op("os.setup", {})
    box.op("vscode.setup_bridge", {})
    box.run("pulseaudio --start --exit-idle-time=-1 >/dev/null 2>&1 || true", True)


def standins(box, task_id):
    if task_id.startswith("0512bb38"):  # test.vsix is not cached: a stand-in with the same extension id
        import sys
        if APP_OPS not in sys.path:
            sys.path.insert(0, APP_OPS)
        import vscode  # noqa: E402 (built on the host, so the same for the container and the VM)
        d = tempfile.mkdtemp(prefix="b06_vsix_", dir=os.environ.get("TMPDIR"))
        p = vscode.build_vsix({"name": "test", "version": "0.0.1", "engines": {"vscode": "^1.60.0"},
                               "contributes": {}}, {}, os.path.join(d, "test.vsix"))
        box.put(p, "/home/user/test.vsix")
        return True
    return False


def run_oracle(box, oracle, log):
    for step in oracle:
        tool, args = step["tool"], step["args"]
        if tool == "focus_window":  # world tool; wmctrl -a stands in for it here
            box.run(["wmctrl", "-a", args["window"]], False)
            time.sleep(0.5)
            continue
        app = tool.split("_", 1)[0]
        op = "%s.%s" % (app, tool.split("_", 1)[1])
        r = box.op(op, args)
        log.append("%s -> %s" % (tool, json.dumps(r)[:240]))
        if r.get("status") == "error":
            raise RuntimeError("%s failed: %s" % (tool, r["error"]))
        rec = r.get("receipt") or {}
        deadline = time.time() + 60
        while rec.get("state") == "running" and time.time() < deadline:
            r = box.op("%s.command_status" % app, {"command_id": rec["id"], "wait_s": 10})
            rec = r.get("receipt") or {}
        time.sleep(0.5)


def replay(app, domain, task):
    """Runs one task; returns the result record (also written to RESULTS/<app>.json)."""
    path = os.path.join(OSWORLD, "evaluation_examples", "examples", domain, task["id"] + ".json")
    with open(path) as f:
        osw = json.load(f)
    rec = {"ran": time.strftime("%Y-%m-%d %H:%M"), "env": ENV_NOTE}
    log = []
    short = task["id"][:8]
    if short in ENV_UNSUPPORTED and TARGET != "vm":
        rec.update(score=None, details="not run: " + ENV_UNSUPPORTED[short])
        return save(app, task["id"], rec)
    box = make_box(short)
    rec["env"] = getattr(box, "env_note", ENV_NOTE)
    tmpdir = tempfile.mkdtemp(prefix="b06_%s_" % short, dir=os.environ.get("TMPDIR"))
    try:
        prepare_box(box)
        used_standin = standins(box, task["id"])
        steps = [s for s in osw.get("config") or [] if not (used_standin and s["type"] == "download")]
        run_steps(box, steps, task["id"], domain, log)
        time.sleep(1)
        run_oracle(box, task["oracle"], log)
        score = evaluate(box, osw["evaluator"], task["id"], domain, tmpdir, log)
        rec.update(score=score, details=("stand-in fixture; " if used_standin else "") + " | ".join(log)[-1500:])
    except FixtureMissing as e:
        rec.update(score=None, details="not run: fixture %s is not in the local OSWorld cache" % e)
    except Exception as e:  # noqa: BLE001 - recorded, then the test fails
        rec.update(score=0.0, details=("error: %s | " % e) + " | ".join(log)[-1200:])
    finally:
        box.close()
    return save(app, task["id"], rec)


def save(app, task_id, rec):
    os.makedirs(RESULTS, exist_ok=True)
    p = os.path.join(RESULTS, app + ("_vm" if TARGET == "vm" else "") + ".json")
    data = {}
    if os.path.exists(p):
        with open(p) as f:
            data = json.load(f)
    data[task_id] = rec
    with open(p, "w") as f:
        json.dump(data, f, indent=1)
    return rec


def coverage_tasks(app, multi=False):
    """The solvable tasks of coverage_<app>.json: the app's own domain, or (multi) its multi_apps tasks."""
    with open(os.path.join(WORLD, "data", "apps", "coverage_%s.json" % app)) as f:
        cov = json.load(f)
    only = os.environ.get("CUW_B06_ONLY", "")
    return [t for t in cov["tasks"] if t["status"] == "solvable" and (t.get("domain") == "multi_apps") == multi
            and (not only or t["id"].startswith(tuple(only.split(","))))]


live = pytest.mark.skipif(not LIVE or (TARGET == "vm" and not VM_SLOT),
                          reason="live replay: set CUW_B06_LIVE=1 (needs docker and the cuw/b06-ide image; or "
                                 "CUW_B06_TARGET=vm and CUW_B06_VM_SLOT for VM)")


@live
@pytest.mark.parametrize("task", coverage_tasks("os"), ids=lambda t: t["id"][:8])
def test_os_oracle_passes_osworld_checker(task):
    rec = replay("os", "os", task)
    if rec["score"] is None:
        pytest.skip(rec["details"])
    assert rec["score"] == 1.0, rec["details"]


@live
@pytest.mark.parametrize("task", coverage_tasks("os", multi=True), ids=lambda t: t["id"][:8])
def test_os_multi_apps_oracle_passes_osworld_checker(task):
    rec = replay("os", "multi_apps", task)
    if rec["score"] is None:
        pytest.skip(rec["details"])
    assert rec["score"] == 1.0, rec["details"]
