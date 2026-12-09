# offline tests of the setup executor (plan checks, launch commands, wmctrl, a full run on a fake VM)
"""The setup executor without a VM: the plan's checks, the launch commands, window matching and a whole run against a
fake VM that answers the few shell commands the executor sends (wmctrl, sha256sum, xdotool)."""
import hashlib
import io
import shlex
import shutil
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

WORLD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORLD / "src" / "vm" / "setup"))
import executor as E  # noqa: E402
import osworld_steps as O  # noqa: E402
import vmclient as V  # noqa: E402


@pytest.fixture
def vm_world(tmp_path):
    """A throwaway world: the real apps.yaml, one input file, a site with code and seed, a mail seed."""
    root = tmp_path / "w"
    (root / "config").mkdir(parents=True)
    shutil.copy(WORLD / "config" / "apps.yaml", root / "config" / "apps.yaml")
    inp = root / "data" / "scenarios" / "t_1" / "inputs"
    inp.mkdir(parents=True)
    (inp / "orders.xlsx").write_bytes(b"fake workbook bytes")
    (root / "data" / "media" / "library" / "music").mkdir(parents=True)
    (root / "data" / "media" / "library" / "music" / "bed.wav").write_bytes(b"RIFF fake")
    (root / "src" / "sites" / "supplier").mkdir(parents=True)
    (root / "src" / "sites" / "supplier" / "server.py").write_text("print('site')\n")
    (root / "data" / "sites" / "supplier").mkdir(parents=True)
    (root / "data" / "sites" / "supplier" / "seed.json").write_text("{}")
    ops = root / "src" / "vm" / "app_ops"
    ops.mkdir(parents=True)
    (ops / "__init__.py").write_text("")
    (ops / "core.py").write_text("# stub\n")
    return root


def add_mail(root: Path) -> None:
    """A stub of mail package (build_bundle as seed.py's) and a scenario mail seed."""
    pkg = root / "src" / "vm" / "mail"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "seed.py").write_text(
        "import json\n"
        "class SeedError(ValueError):\n    pass\n"
        "def build_bundle(seed, data_dir, library_dir=None):\n"
        "    s = json.load(open(seed))\n"
        "    if s.get('format') != 'cuw-mail-seed/1':\n        raise SeedError('format must be cuw-mail-seed/1')\n"
        "    return {'format': 'cuw-mail-bundle/1', 'seed': s, 'sha256': 'f' * 64}\n")
    d = root / "data" / "scenarios" / "t_1" / "mail"
    d.mkdir(parents=True)
    (d / "seed.json").write_text('{"format": "cuw-mail-seed/1", "account": {"email": "a@b.test"}, '
                                 '"messages": [{"id": "m1"}]}')


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def scenario(**start):
    base = {"files": [{"src": "inputs/orders.xlsx", "dst": "/home/user/Documents/orders.xlsx",
                       "sha256": sha(b"fake workbook bytes")}],
            "windows": [{"app": "calc", "open": "/home/user/Documents/orders.xlsx"}], "front": "calc"}
    base.update(start)
    return {"id": "t_1", "start": base}


# ------------------------------------------------------------------ plan
def test_resolve_src_roots(vm_world):
    assert E.resolve_src(vm_world, "t_1", "inputs/a.txt") == vm_world / "data/scenarios/t_1/inputs/a.txt"
    assert E.resolve_src(vm_world, "t_1", "library/music/bed.wav") == vm_world / "data/media/library/music/bed.wav"
    assert E.resolve_src(vm_world, "t_1", "data/sites/x.json") == vm_world / "data/sites/x.json"
    for bad in ("/etc/passwd", "../../x", "", None):
        with pytest.raises(E.SetupError):
            E.resolve_src(vm_world, "t_1", bad)


def test_plan_ok(vm_world):
    p = E.plan(scenario(files=[
        {"src": "inputs/orders.xlsx", "dst": "/home/user/Documents/orders.xlsx", "sha256": sha(b"fake workbook bytes")},
        {"src": "library/music/bed.wav", "dst": "/home/user/Music/bed.wav", "sha256": sha(b"RIFF fake")}],
        sites=["supplier"]), vm_world)
    assert [f["dst"] for f in p["files"]] == ["/home/user/Documents/orders.xlsx", "/home/user/Music/bed.wav"]
    assert p["sites"][0]["port"] == 8101 and p["sites"][0]["host"] == "tarnwicksupply.com" and "supplier.test" in p["sites"][0]["hosts"]
    assert p["windows"][0]["command"].endswith("/home/user/Documents/orders.xlsx")
    assert p["front"] == "calc"


def test_plan_reports_every_problem(vm_world):
    sc = scenario(files=[{"src": "inputs/orders.xlsx", "dst": "relative/path", "sha256": "0" * 64},
                         {"src": "inputs/missing.xlsx", "dst": "/home/user/x", "sha256": "0" * 64}],
                  sites=["supplier", "nosuch"], windows=[{"app": "calc"}, {"app": "paint"}], front="chrome",
                  mail={"seed": "mail/seed.json"})
    with pytest.raises(E.SetupError) as ei:
        E.plan(sc, vm_world)
    msg = str(ei.value)
    for want in ("must be an absolute VM path", "the scenario pins", "missing.xlsx does not exist",
                 "unknown site 'nosuch'", "unknown app 'paint'", "front: 'chrome'", "mail: seed",
                 "src/vm/mail/seed.py"):
        assert want in msg, want


def test_site_overlay_from_the_scenario(vm_world):
    ov = vm_world / "data" / "scenarios" / "t_1" / "sites" / "supplier"
    ov.mkdir(parents=True)
    (ov / "overlay.json").write_text('{"tables": {"product": [{"sku": "X-1"}]}}')
    p = E.plan(scenario(sites=["supplier"]), vm_world)
    assert p["sites"][0]["overlay"] == str(ov / "overlay.json")
    assert E.plan(scenario(sites=["supplier"], ), vm_world)["sites"][0]["seed"].endswith("data/sites/supplier")


def test_plan_site_without_code(vm_world):
    with pytest.raises(E.SetupError, match="crm has no code"):
        E.plan(scenario(sites=["crm"]), vm_world)


def test_plan_osworld_steps_checked(vm_world):
    with pytest.raises(E.SetupError, match="googledrive"):
        E.plan(scenario(osworld_config=[{"type": "googledrive", "parameters": {}}]), vm_world)
    p = E.plan(scenario(osworld_config=[{"type": "execute", "parameters": {"command": ["true"]}}]), vm_world)
    assert p["osworld_config"][0]["type"] == "execute"


def test_check_steps():
    assert O.check_steps([{"type": "launch", "parameters": {"command": ["x"]}}, {"type": "sleep", "parameters": {}}]) == []
    errs = O.check_steps([{"type": "bogus", "parameters": {}}, {"parameters": {}}, {"type": "proxy", "parameters": {}}])
    assert len(errs) == 3
    assert O.check_steps("nope") == ["osworld_config must be a list"]


# ------------------------------------------------------------------ launch commands and windows
def test_launch_command_quotes_path_and_drops_missing_path():
    spec = E.WindowSpec("calc", "calc", 'soffice --calc --norestore "--accept=socket,host=127.0.0.1,port=2002;urp;" {path}',
                        ("libreoffice-calc",), ())
    with_path = E.launch_command(spec, "/home/user/My Files/a b.xlsx")
    assert shlex.split(with_path)[-1] == "/home/user/My Files/a b.xlsx"
    bare = E.launch_command(spec, None)
    assert "{path}" not in bare
    assert shlex.split(bare) == ["soffice", "--calc", "--norestore", "--accept=socket,host=127.0.0.1,port=2002;urp;"]
    term = E.WindowSpec("os", "terminal", "gnome-terminal --working-directory={path}", (), ("user@",))
    assert E.launch_command(term, None) == "gnome-terminal"
    assert E.launch_command(term, "/tmp/x y") == "gnome-terminal --working-directory='/tmp/x y'"
    with pytest.raises(E.SetupError):
        E.launch_command(E.WindowSpec("a", "a", "  ", (), ()), None)


def test_window_specs_from_apps_yaml(vm_world):
    specs = E.load_window_specs(vm_world)
    assert {"calc", "chrome", "audacity", "os"} <= set(specs)
    assert [w.name for w in specs["os"]] == ["terminal", "files", "settings"]


def test_parse_wmctrl_and_match():
    text = ("0x02c00011  0 shotcut.Shotcut       user-virtual-machine Untitled - Shotcut\n"
            "0x00600098  0 libreoffice.libreoffice-calc  user-virtual-machine orders.xlsx - LibreOffice Calc\n"
            "0x01e00003 -1 gjs.Gjs  user-virtual-machine @!0,0;BDHF\n"
            "garbage line\n")
    wins = E.parse_wmctrl_lx(text)
    assert [w.id for w in wins] == ["0x02c00011", "0x00600098", "0x01e00003"]
    assert wins[1].title == "orders.xlsx - LibreOffice Calc" and wins[1].int_id == 0x00600098
    calc = E.WindowSpec("calc", "calc", "x", ("libreoffice-calc",), (" - LibreOffice Calc",))
    assert E.window_matches(wins[1], calc) and not E.window_matches(wins[0], calc)
    by_title = E.WindowSpec("os", "terminal", "x", (), ("user@",))
    assert not E.window_matches(wins[2], by_title)


def test_tar_dirs_skips_caches(tmp_path):
    (tmp_path / "pkg" / "__pycache__").mkdir(parents=True)
    (tmp_path / "pkg" / "a.py").write_text("x = 1\n")
    (tmp_path / "pkg" / "b.pyc").write_bytes(b"\0")
    (tmp_path / "pkg" / "__pycache__" / "a.cpython-312.pyc").write_bytes(b"\0")
    names = tarfile.open(fileobj=io.BytesIO(E.tar_dirs([(tmp_path / "pkg", "cuw_mail")]))).getnames()
    assert sorted(names) == ["cuw_mail", "cuw_mail/a.py"]


# ------------------------------------------------------------------ a whole run on a fake VM
CLASSES = {"soffice --calc": ("libreoffice.libreoffice-calc", "orders.xlsx - LibreOffice Calc"),
           "audacity": ("audacity.Audacity", "Audacity"),
           "google-chrome": ("google-chrome.Google-chrome", "New Tab - Google Chrome"),
           "code ": ("code.Code", "Visual Studio Code"),
           "gnome-terminal": ("gnome-terminal-server.Gnome-terminal", "user@user-virtual-machine: ~"),
           "thunderbird": ("Mail.thunderbird", "Inbox - Mozilla Thunderbird"),
           "shotcut ": ("shotcut.Shotcut", "cut.mlt - Shotcut")}


class FakeVM:
    """Answers the executor's shell commands from an in-memory desktop."""

    base_url = "http://fake-vm"

    def __init__(self, corrupt_uploads=False, crash_first=(), startup=(), op_fail=()):
        self.files, self.wins, self.cmds, self.launched, self.ops = {}, [], [], [], []
        self.active, self.next_id, self.corrupt = None, 0x02000001, corrupt_uploads
        self.crash_first, self.dying = set(crash_first), set()   # apps whose first window vanishes once seen
        self.startup = set(startup)    # apps that first show "<App> is starting up..." and replace it two polls later
        self.pending = []              # [polls left, startup window id, main window]
        self.op_fail = set(op_fail)
        self.has_layout = True
        # core.ping's view: every app of the real apps.yaml loaded, no load errors (tests change these)
        self.loaded_apps = sorted((yaml.safe_load((WORLD / "config" / "apps.yaml").read_text()) or {})["apps"])
        self.load_errors = {}
        self.marker = None             # /home/user/.cuw/setup_done.json once a setup ran
        self.manifest = None           # /etc/cuw/manifest.json's kept keys (None: a disk without one)
        self.router_code = None        # what curl through the router answers (None: the same as the site)
        self.clock_offset = None       # the VM's clock minus the host's (None: `date` answers nothing)

    def execute(self, command, shell=False, timeout=130.0):
        """app_ops through /execute: python3 -c CODE REQUEST; replies ok unless the op is in op_fail."""
        import json
        if command[:2] == ["/usr/bin/python3", "-c"] and "cuw_mail import profile" in command[2]:
            self.mail_view_code = command[2]                       # the mail_view step's prefs.js edit
            return {"output": json.dumps({"profile": "/home/user/.thunderbird/p", "prefs": 0}) + "\n",
                    "returncode": 0, "error": ""}
        req = json.loads(command[-1])
        self.ops.append(req)
        ok = req["op"] not in self.op_fail
        rep = {"ok": ok, "status": "completed" if ok else "failed", "op": req["op"],
               "receipt": {"summary": "done", "version": "cuw-app_ops-test", "ops": 3, "apps": self.loaded_apps,
                           "load_errors": self.load_errors} if ok else None,
               "error": None if ok else {"code": "unavailable", "message": "nope"}}
        return {"output": json.dumps(rep) + "\n", "returncode": 0, "error": ""}

    def _win_lines(self):
        return "\n".join("0x%08x  0 %s  user-virtual-machine %s" % (i, c, t) for i, c, t in self.wins)

    def sh(self, script, timeout=130.0):
        self.cmds.append(script)
        out = ""
        if E.IMAGE_MANIFEST in script and E.SETUP_MARKER in script and "test -e" in script:
            import json
            lines = [json.dumps(self.manifest)] if self.manifest else []
            if self.marker:
                lines += ["MARKER", self.marker]
            out = "\n".join(lines)
        elif script.startswith("mkdir -p %s && printf" % E.VM_ROOT) and script.endswith("> " + E.SETUP_MARKER):
            self.marker = shlex.split(script.split("printf '%s\\n' ", 1)[1].rsplit(" > ", 1)[0])[0]
        elif script.startswith("curl -s -o /dev/null") and "http://1.1.1.1/" in script:
            out = "000"                                            # the offline step's probe: no internet
        elif script.startswith("curl -s -o /dev/null") and "http://127.0.0.1:" not in script and self.router_code:
            out = self.router_code                                 # http://<site name><health>, by name
        elif script.startswith("curl -s -o /dev/null"):
            out = "200"
        elif script == "date +%s.%N" and self.clock_offset is not None:
            import time as _t
            out = "%.6f" % (_t.time() + self.clock_offset)
        elif script.startswith("wmctrl -m"):
            out = "Name: GNOME Shell\nshell_up"
        elif "gsettings set org.gnome.desktop.interface cursor-size" in script:   # the cursor step reads it back
            out = script.split("cursor-size ", 1)[1].split()[0]
        elif script.startswith("sha256sum"):
            out = "\n".join("%s  %s" % (sha(self.files[p]), p) for p in shlex.split(script)[1:] if p in self.files)
        elif script == "wmctrl -lx":
            out = self._win_lines()
            self.wins = [w for w in self.wins if w[0] not in self.dying]   # seen once, then the app "crashes"
            self.dying.clear()
            for p in self.pending:
                p[0] -= 1
                if p[0] == 0:   # the start-up window goes, the main window comes
                    self.wins = [w for w in self.wins if w[0] != p[1]] + [p[2]]
            self.pending = [p for p in self.pending if p[0] > 0]
        elif script.startswith("wmctrl -i -a"):
            self.active = int(script.split()[-1], 16)
        elif script.startswith("xdotool getactivewindow"):
            out = str(self.active or 0)
        elif script.startswith("wmctrl -lG"):
            out = "70 27 1850 1053"
        elif script.endswith("&& echo copied"):
            out = "copied" if self.has_layout else ""     # the image's saved Shotcut layout (cuw has it)
        return {"output": out, "returncode": 0, "error": ""}

    def sh_ok(self, script, timeout=130.0):
        return self.sh(script, timeout)["output"]

    def sudo(self, script, timeout=130.0):
        self.cmds.append("sudo: " + script)
        if script.startswith("date -s @"):
            import time as _t
            self.clock_offset = float(script.split("@", 1)[1].split()[0]) - _t.time()
            return {"output": "", "returncode": 0, "error": ""}
        if "timedatectl set-timezone" in script:
            self.tz = shlex.split(script.split("set-timezone ", 1)[1].split(" &&", 1)[0])[0]
            return {"output": self.tz + "\n", "returncode": 0, "error": ""}
        when = shlex.split(script.split("date -s ", 1)[1].split(" >", 1)[0])[0] if "date -s " in script else ""
        return {"output": "%s HKT\n" % when, "returncode": 0, "error": ""}

    def upload(self, local, dst, timeout=300.0):
        data = Path(local).read_bytes()
        self.files[dst] = data + (b"x" if self.corrupt else b"")

    def upload_bytes(self, data, dst, timeout=120.0):
        self.files[dst] = data

    def launch(self, command, shell=False, timeout=30.0):
        self.launched.append(command)
        for key, (cls, title) in CLASSES.items():
            if key in command:
                if any(w[1] == cls for w in self.wins) and key == "code ":
                    # VS Code hands a second path to its running window, which shows the file in its title
                    fname = shlex.split(command)[-1].rsplit("/", 1)[-1]
                    self.wins = [(i, c, "%s - lab - Visual Studio Code" % fname if c == cls else t)
                                 for i, c, t in self.wins]
                    break
                if key in self.startup:
                    self.wins.append((self.next_id, cls, "%s is starting up..." % title))
                    self.pending.append([2, self.next_id, (self.next_id + 1, cls, title)])
                    self.next_id += 2
                    break
                self.wins.append((self.next_id, cls, title))
                if key in self.crash_first:
                    self.crash_first.discard(key)
                    self.dying.add(self.next_id)
                self.next_id += 1
        return {"_http": 200}

    def screenshot(self, timeout=10.0):
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (64, 36), (40, 40, 40)).save(buf, "PNG")
        return buf.getvalue()


@pytest.fixture(autouse=True)
def quick_confirm(monkeypatch):
    monkeypatch.setattr(E, "CONFIRM_S", 0.05)


def test_run_on_fake_vm(vm_world):
    vm = FakeVM()
    sc = scenario(windows=[{"app": "calc", "open": "/home/user/Documents/orders.xlsx"},
                           {"app": "audacity"}, {"app": "chrome", "open": "http://supplier.test/"}], front="calc")
    p = E.plan(sc, vm_world)
    ex = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3)
    rep = ex.run(p)
    assert rep["ok"], rep
    assert list(rep["steps"]) == ["desktop", "cursor", "image", "files", "app_ops", "offline", "windows", "front", "settle"]
    assert [o["op"] for o in vm.ops] == ["core.ping"]
    assert rep["steps"]["app_ops"]["result"]["version"] == "cuw-app_ops-test"
    names = tarfile.open(fileobj=io.BytesIO(vm.files["/tmp/cuw/cuw_pkgs.tgz"])).getnames()
    assert "cuw_app_ops/core.py" in names
    assert vm.files["/home/user/Documents/orders.xlsx"] == b"fake workbook bytes"
    opened = rep["steps"]["windows"]["result"]
    assert [o["app"] for o in opened] == ["calc", "audacity", "chrome"]
    assert any(c.startswith("wmctrl -i -r %s -b add,maximized_vert,maximized_horz" % opened[0]["id"]) for c in vm.cmds)
    # Chrome's stderr goes where OSWorld's CDP readiness check reads it, and the 9222 bridge is started
    assert vm.launched[2].endswith("2>%s" % E.CHROME_STDERR_LOG)
    assert any("socat tcp-listen:9222" in c for c in vm.cmds)
    assert rep["steps"]["front"]["result"]["id"] == opened[0]["id"]
    # one motion inside the front window (LibreOffice's origin), then the pointer rests on the top bar
    moves = [c for c in vm.cmds if c.startswith("xdotool mousemove")]
    assert moves == ["xdotool mousemove %d %d" % (70 + 1850 - 120, 27 + 1053 // 2),
                     "xdotool mousemove %d %d" % E.POINTER_REST]
    assert rep["steps"]["front"]["result"]["pointer"] == list(E.POINTER_REST)
    assert rep["steps"]["settle"]["result"]["settled"] is True


def test_window_that_vanishes_is_launched_again(vm_world):
    vm = FakeVM(crash_first={"audacity"})
    sc = scenario(windows=[{"app": "audacity"}, {"app": "calc", "open": "/home/user/Documents/orders.xlsx"}])
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(E.plan(sc, vm_world))
    assert rep["ok"], rep
    opened = rep["steps"]["windows"]["result"]
    assert opened[0]["app"] == "audacity" and opened[0]["relaunched"] is True and opened[1]["relaunched"] is False
    assert sum("audacity" in c for c in vm.launched) == 2


def test_run_fails_on_sha_mismatch_inside_vm(vm_world):
    vm = FakeVM(corrupt_uploads=True)
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None).run(E.plan(scenario(), vm_world))
    assert rep["ok"] is False
    assert rep["steps"]["files"]["ok"] is False and "sha256 differs" in rep["steps"]["files"]["error"]
    assert "windows" not in rep["steps"]


def test_run_fails_when_window_never_appears(vm_world):
    vm = FakeVM()
    vm.launch = lambda command, shell=False, timeout=30.0: {"_http": 200}   # nothing ever opens
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=1.5).run(
        E.plan(scenario(), vm_world))
    assert rep["ok"] is False and "no calc window" in rep["steps"]["windows"]["error"]


def test_startup_window_is_never_taken(vm_world):
    """Audacity first shows "Audacity is starting up..." and replaces it by its main window: the executor waits for
 the main one, maximizes it and brings it to the front by its id."""
    vm = FakeVM(startup={"audacity"})
    sc = scenario(windows=[{"app": "audacity"}], front="audacity")
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=10).run(E.plan(sc, vm_world))
    assert rep["ok"], rep
    got = rep["steps"]["windows"]["result"][0]
    assert got["title"] == "Audacity" and "starting up" not in got["title"]
    assert not any("starting up" in w["title"] for w in rep["windows_now"])
    assert rep["steps"]["front"]["result"]["id"] == got["id"]
    assert any(c == "wmctrl -i -r %s -b add,maximized_vert,maximized_horz" % got["id"] for c in vm.cmds)


def test_is_startup_window():
    w = E.Win("0x1", "0", "gimp.Gimp", "h", "GIMP Startup")
    assert E.is_startup_window(w, "gimp") and not E.is_startup_window(w, "calc")
    assert not E.is_startup_window(E.Win("0x2", "0", "gimp.Gimp", "h", "GNU Image Manipulation Program"), "gimp")


def test_files_and_run_in_vscode_and_terminal(vm_world):
    vm = FakeVM()
    sc = scenario(files=[], windows=[
        {"app": "vscode", "open": "/home/user/lab", "files": ["/home/user/lab/a.py", "/home/user/lab/b c.csv"],
         "run": "python3 a.py 'b c.csv'"},
        {"app": "os", "window": "terminal", "open": "/home/user/lab", "run": "ls -la"}], front="vscode")
    p = E.plan(sc, vm_world)
    assert p["windows"][0]["file_commands"] == ["code /home/user/lab/a.py", "code '/home/user/lab/b c.csv'"]
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(p)
    assert rep["ok"], rep
    assert vm.launched[:3] == ["code /home/user/lab", "code /home/user/lab/a.py", "code '/home/user/lab/b c.csv'"]
    opened = rep["steps"]["windows"]["result"]
    assert opened[0]["files"] == 2 and opened[0]["ran"] and opened[1]["ran"]
    typed = [c for c in vm.cmds if c.startswith("xdotool type")]
    first = shlex.split(typed[0].split(" && ")[0])
    assert len(typed) == 2 and first[-1] == "python3 a.py 'b c.csv'" and first[-2] == "-" * 2   # end of options
    i_grave = next(i for i, c in enumerate(vm.cmds) if "ctrl+grave" in c)
    assert i_grave < vm.cmds.index(typed[0])                      # VS Code's terminal opened before typing
    assert sum("ctrl+grave" in c for c in vm.cmds) == 1           # GNOME Terminal needs no shortcut


def test_plan_refuses_bad_files_and_run(vm_world):
    sc = scenario(windows=[{"app": "calc", "open": "/home/user/a.xlsx", "files": ["rel.xlsx"], "run": "ls"},
                           {"app": "os", "window": "terminal", "run": "a\nb"}])
    with pytest.raises(E.SetupError) as ei:
        E.plan(sc, vm_world)
    msg = str(ei.value)
    assert "files must be absolute" in msg and "run needs a terminal" in msg and "run must be one line" in msg


def test_mail_seeded_through_thunderbird_ops(vm_world):
    add_mail(vm_world)
    vm = FakeVM()
    sc = scenario(mail={"seed": "mail/seed.json"}, windows=[{"app": "thunderbird", "open": ""}], front="thunderbird")
    p = E.plan(sc, vm_world)
    assert p["mail"]["messages"] == 1 and p["windows"][0]["command"] == "thunderbird"
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(p)
    assert rep["ok"], rep
    assert list(rep["steps"]) == ["desktop", "cursor", "image", "files", "app_ops", "mail", "mail_view", "offline", "windows", "mail_ready",
                                  "front", "settle"]
    assert [o["op"] for o in vm.ops] == ["core.ping", "thunderbird.load_seed", "thunderbird.wait_ready"]
    # B14: the seeded profile's lists start unthreaded, written with prefs writer before Thunderbird starts
    assert "set_prefs" in vm.mail_view_code and "mailnews.default_view_flags" in vm.mail_view_code
    assert rep["steps"]["mail_view"]["result"]["prefs"] == 0
    assert vm.ops[1]["args"] == {"bundle_path": E.MAIL_BUNDLE_VM, "stop_thunderbird": True}
    import json
    assert json.loads(vm.files[E.MAIL_BUNDLE_VM])["format"] == "cuw-mail-bundle/1"
    names = tarfile.open(fileobj=io.BytesIO(vm.files["/tmp/cuw/cuw_pkgs.tgz"])).getnames()
    assert "cuw_mail/seed.py" in names


def test_mail_seed_errors_surface_in_plan(vm_world):
    add_mail(vm_world)
    (vm_world / "data" / "scenarios" / "t_1" / "mail" / "seed.json").write_text('{"format": "old"}')
    with pytest.raises(E.SetupError, match="format must be cuw-mail-seed/1"):
        E.plan(scenario(mail={"seed": "mail/seed.json"}), vm_world)


def test_failed_op_fails_the_step(vm_world):
    add_mail(vm_world)
    vm = FakeVM(op_fail={"thunderbird.load_seed"})
    sc = scenario(mail={"seed": "mail/seed.json"}, windows=[{"app": "thunderbird"}], front="thunderbird")
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(E.plan(sc, vm_world))
    assert rep["ok"] is False and "thunderbird.load_seed failed" in rep["steps"]["mail"]["error"]
    assert "windows" not in rep["steps"]


def test_real_scenarios_plan_on_the_world():
    """Every scenario in config/scenarios that only needs what exists today plans cleanly; a scenario waiting on another agent's file is skipped with its reason."""
    import yaml
    done, waiting = 0, []
    for f in sorted((WORLD / "config" / "scenarios").rglob("*.yaml")):
        sc = yaml.safe_load(f.read_text())
        try:
            E.plan(sc, WORLD)
            done += 1
        except E.SetupError as e:
            waiting.append((f.stem, str(e).splitlines()[1:3]))
    assert done >= 1, waiting


# ------------------------------------------------------------------ vmclient helpers
def test_slot_ports_and_url():
    assert V.slot_url(21) == "http://127.0.0.1:15121"
    assert V.slot_ports(29) == {"server": 15129, "vnc": 18129, "chrome_devtools": 19329, "vlc_http": 18229,
                                "desktop_audio": 18329, "container": "cuw-vm-29"}
    for bad in (0, 9, 20, 30):
        with pytest.raises(ValueError):
            V.slot_ports(bad)


def test_parse_json_line():
    assert V.parse_json_line('noise\n{"a": 1}\n{bad\n') == {"a": 1}
    assert V.parse_json_line("") is None
    assert V.parse_json_line("[1, 2]") is None


# ------------------------------------------------------------------ loop 1, second pass: requests , S3, S5
def test_app_ops_upload_is_exactly_the_harness_package(vm_world):
    """B15: the files uploaded as cuw_app_ops are WorldOps.upload_files's: top-level *.py, none named test*.
 B05: cuw_mail goes without dev/ and tests/."""
    ops = vm_world / "src" / "vm" / "app_ops"
    (ops / "test_helpers.py").write_text("x = 1\n")
    (ops / "notes.txt").write_text("not a module\n")
    (ops / "sub").mkdir()
    (ops / "sub" / "deep.py").write_text("y = 2\n")
    add_mail(vm_world)
    (vm_world / "src" / "vm" / "mail" / "dev").mkdir()
    (vm_world / "src" / "vm" / "mail" / "dev" / "container.sh").write_text("echo\n")
    (vm_world / "src" / "vm" / "mail" / "addon").mkdir()
    (vm_world / "src" / "vm" / "mail" / "addon" / "manifest.json").write_text("{}")
    vm = FakeVM()
    ex = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None)
    ex.report = {"steps": {}}
    res = ex.install_app_ops()
    names = sorted(tarfile.open(fileobj=io.BytesIO(vm.files["/tmp/cuw/cuw_pkgs.tgz"])).getnames())
    assert [n for n in names if n.startswith("cuw_app_ops")] == ["cuw_app_ops/__init__.py", "cuw_app_ops/core.py"]
    assert "cuw_mail/addon/manifest.json" in names and "cuw_mail/seed.py" in names
    assert not any(n.startswith("cuw_mail/dev") for n in names)
    assert [f["name"] for f in res["files"]] == ["__init__.py", "core.py"]
    assert res["files"][1]["sha256"] == sha(b"# stub\n") and res["packages"] == ["cuw_app_ops", "cuw_mail"]


def test_app_ops_package_files_match_the_harness_rule():
    """The world's real package, by rule in harness/src/tau2/desktop/app_ops.py."""
    pkg = WORLD / "src" / "vm" / "app_ops"
    want = [p.name for p in sorted(pkg.glob("*.py")) if not p.name.startswith("test")]
    assert [n for n, _, _ in E.app_ops_package_files(WORLD)] == want and "core.py" in want


def test_mail_seed_sha256_pin(vm_world):
    add_mail(vm_world)
    seed = vm_world / "data" / "scenarios" / "t_1" / "mail" / "seed.json"
    good = hashlib.sha256(seed.read_bytes()).hexdigest()
    assert E.plan(scenario(mail={"seed": "mail/seed.json", "sha256": good}), vm_world)["mail"]["messages"] == 1
    with pytest.raises(E.SetupError, match="the scenario pins"):
        E.plan(scenario(mail={"seed": "mail/seed.json", "sha256": "0" * 64}), vm_world)


def test_ide_setup_ops_run_before_the_windows(vm_world):
    """B06: os.setup (the terminal's bash hook) and vscode.setup_bridge run once the ops are in, before VS Code
 starts (argv.json and the bridge are read at its start)."""
    vm = FakeVM()
    sc = dict(scenario(files=[], windows=[{"app": "vscode", "open": "/home/user/lab"}], front="vscode"),
              apps=["vscode", "os"])
    p = E.plan(sc, vm_world)
    assert [o["op"] for o in p["ide_setup"]] == ["os.setup", "vscode.setup_bridge"]
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(p)
    assert rep["ok"], rep
    assert list(rep["steps"]) == ["desktop", "cursor", "image", "app_ops", "ide", "offline", "windows", "front", "settle"]
    assert [o["op"] for o in vm.ops] == ["core.ping", "os.setup", "vscode.setup_bridge"]
    only_os = E.plan(dict(scenario(files=[], windows=[{"app": "os", "window": "terminal"}], front="os"),
                          apps=["os"]), vm_world)
    assert [o["op"] for o in only_os["ide_setup"]] == ["os.setup"]
    assert E.plan(dict(scenario(), apps=["calc"]), vm_world)["ide_setup"] == []
    # without app_ops (--no-app-ops) there is nothing to run them with: the step is skipped
    vm2 = FakeVM()
    rep2 = E.Executor(vm2, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3,
                      upload_ops=False).run(p)
    assert rep2["ok"] and "ide" not in rep2["steps"] and vm2.ops == []


MLT = ('<?xml version="1.0"?>\n<mlt><playlist id="main_bin">'
       '<property name="shotcut:projectNote">%s</property></playlist></mlt>\n')


@pytest.mark.parametrize("note,layout", [("Super: Abena Mensah, Head of Design", "notes"), ("", None),
                                         (None, None)])
def test_shotcut_project_with_notes_opens_with_the_notes_panel(vm_world, note, layout):
    """S5: a project that carries notes opens with Shotcut's Notes panel shown (the image's saved layout copied
 into place before Shotcut starts); a project without notes keeps the default layout."""
    inp = vm_world / "data" / "scenarios" / "t_1" / "inputs"
    body = (MLT % note if note is not None else "<mlt></mlt>\n").encode()
    (inp / "cut.mlt").write_bytes(body)
    sc = scenario(files=[{"src": "inputs/cut.mlt", "dst": "/home/user/Videos/cut.mlt", "sha256": sha(body)}],
                  windows=[{"app": "shotcut", "open": "/home/user/Videos/cut.mlt"}], front="shotcut")
    p = E.plan(sc, vm_world)
    assert p["windows"][0]["layout"] == layout
    vm = FakeVM()
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(p)
    assert rep["ok"], rep
    cps = [i for i, c in enumerate(vm.cmds) if E.SHOTCUT_NOTES_LAYOUT in c]
    if layout:
        assert len(cps) == 1 and E.SHOTCUT_CONF in vm.cmds[cps[0]]
        assert rep["steps"]["windows"]["result"][0]["layout"] == "notes"
    else:
        assert cps == []


def test_project_has_notes(tmp_path):
    f = tmp_path / "a.mlt"
    f.write_text(MLT % "  ")
    assert not E.project_has_notes(f)
    f.write_text(MLT % "Abena &amp; team")
    assert E.project_has_notes(f)
    assert not E.project_has_notes(tmp_path / "missing.mlt")


def test_clock(vm_world):
    """S3: start.clock sets the VM's local time before the files land (network time off)."""
    assert E.parse_clock("2026-10-14T10:00") == "2026-10-14 10:00:00"
    assert E.parse_clock("2026-10-14 09:58:30") == "2026-10-14 09:58:30"
    for bad in ("2026-13-01T10:00", "yesterday", "", None, "2026-10-14"):
        with pytest.raises(E.SetupError):
            E.parse_clock(bad)
    p = E.plan(scenario(clock="2026-10-14T10:00"), vm_world)
    assert p["clock"] == "2026-10-14 10:00:00"
    vm = FakeVM()
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(p)
    assert rep["ok"], rep
    assert list(rep["steps"])[:5] == ["desktop", "cursor", "image", "clock", "files"]
    assert rep["steps"]["clock"]["result"]["clock"].startswith("2026-10-14 10:00:00")
    sudo = [c for c in vm.cmds if c.startswith("sudo: ")]
    assert "timedatectl set-ntp false" in sudo[0] and "date -s '2026-10-14 10:00:00'" in sudo[0]
    with pytest.raises(E.SetupError, match="clock"):
        E.plan(scenario(clock="soon"), vm_world)
    assert E.plan(scenario(), vm_world)["clock"] is None




# ------------------------------------------------------------------ the session
class FakeOpsVM(FakeVM):
    """core.run replies for a session: a long-running op that completes on the second poll."""

    def __init__(self):
        super().__init__()
        self.polls = 0

    def execute(self, command, shell=False, timeout=130.0):
        import json
        req = json.loads(command[-1])
        self.ops.append(req)
        op = req["op"]
        if op == "core.ping":
            rep = {"ok": True, "status": "completed", "op": op, "receipt": {"summary": "1 op.", "version": "t"}}
        elif op == "calc.write_range":
            rep = {"ok": True, "status": "completed", "op": op, "receipt": {"summary": "Wrote 2 cells."}}
        elif op == "vscode.run_in_terminal":
            rep = {"ok": True, "status": "completed", "op": op,
                   "receipt": {"summary": "Started.", "id": "c1", "state": "running"},
                   "detail": {"poll": {"op": "vscode.command_status", "args": {"command_id": "c1"}}}}
        elif op == "vscode.command_status":
            self.polls += 1
            state = "completed" if self.polls >= 2 else "running"
            rep = {"ok": True, "status": "completed", "op": op, "receipt": {"summary": state, "state": state}}
        else:
            rep = {"ok": False, "status": "failed", "op": op, "error": {"code": "invalid_args", "message": "no"}}
        return {"output": "noise\n" + json.dumps(rep) + "\n", "returncode": 0, "error": ""}


def test_session_runs_tool_calls_through_the_op_table(monkeypatch):
    import session as S
    monkeypatch.setattr(S, "POLL_EVERY_S", 0.01)
    s = S.VMSession(slot=28, owner="b13", log=lambda m: None)
    vm = FakeRunPythonVM()
    s.client = vm
    out = s.run([{"tool": "calc_write_range", "args": {"sheet": "S", "top_left": "A1", "tsv": "1\t2"}},
                 {"tool": "vscode_run_in_terminal", "args": {"command": "python3 a.py"}},
                 {"tool": "zoom", "args": {"target": "A1"}},
                 {"tool": "no_such_tool", "args": {}},
                 {"tool": "calc_sort_range", "args": {}}])
    assert [o["op"] for o in vm.ops][:3] == ["core.ping", "calc.write_range", "vscode.run_in_terminal"]
    assert out[0]["ok"] and out[0]["tool"] == "calc_write_range"
    assert out[1]["final"]["state"] == "completed" and vm.polls == 2
    assert out[2]["status"] == "skipped"                         # zoom runs on the host, not in the VM
    assert out[3]["ok"] is False and out[3]["error"]["code"] == "unknown_tool"
    assert out[4]["ok"] is False and out[4]["error"]["code"] in ("invalid_args", "unknown_tool")
    # a tool the op table does not list yet runs by the naming rule <app>_<verb> -> <app>.<verb>
    s.tools = {k: v for k, v in s.tools.items() if k != "calc_write_range"}
    assert S.tool_spec(s.tools, "calc_write_range")["op"] == "calc.write_range"
    assert S.tool_spec(s.tools, "nosuchapp_do") is None and S.tool_spec(s.tools, "calc") is None
    assert s.run([{"tool": "calc_write_range", "args": {}}])[0]["ok"] is True


def test_session_op_never_raises_on_a_failed_op(monkeypatch):
    import session as S
    s = S.VMSession(slot=28, owner="b13", log=lambda m: None)
    vm = FakeRunPythonVM()
    s.client = vm
    rep = s.op("calc.nothing", {})
    assert rep["ok"] is False and rep["error"]["code"] == "invalid_args"
    vm.execute = lambda command, shell=False, timeout=130.0: {"output": "Traceback ...", "returncode": 1, "error": ""}
    rep = s.op("calc.snapshot", {})
    assert rep["ok"] is False and rep["error"]["code"] == "transport"


def test_notes_layout_falls_back_to_show_panel_on_an_older_disk(vm_world):
    """A disk without the saved layout (cuw): the copy reports nothing, and setup op shows the panel."""
    inp = vm_world / "data" / "scenarios" / "t_1" / "inputs"
    body = (MLT % "notes").encode()
    (inp / "cut.mlt").write_bytes(body)
    sc = scenario(files=[{"src": "inputs/cut.mlt", "dst": "/home/user/Videos/cut.mlt", "sha256": sha(body)}],
                  windows=[{"app": "shotcut", "open": "/home/user/Videos/cut.mlt"}], front="shotcut")
    for copied, want in ((True, "notes"), (False, "notes (shotcut.show_panel)")):
        vm = FakeVM()
        vm.has_layout = copied
        rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(E.plan(sc, vm_world))
        assert rep["ok"], rep
        assert rep["steps"]["windows"]["result"][0]["layout"] == want
        assert ("shotcut.show_panel" in [o["op"] for o in vm.ops]) is (not copied)


# ------------------------------------------------------------------ loop 2: review findings (to 23)
def test_image_manifest_in_report_and_a_reused_vm_is_refused(vm_world):
    """and 22: the report says which disk the VM runs; a second setup on the same VM is refused."""
    vm = FakeVM()
    vm.manifest = {"version": "cuw-vm", "disk": "cuw.qcow2", "built_at": "2026-10-19T22:14:41Z"}
    p = E.plan(scenario(), vm_world)
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(p)
    assert rep["ok"], rep
    assert rep["image"]["disk"] == "cuw.qcow2" and rep["steps"]["image"]["result"]["image"]["version"] == "cuw-vm"
    assert '"scenario": "t_1"' in vm.marker and "cuw.qcow2" in vm.marker
    n_launched = len(vm.launched)
    again = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(p)
    assert again["ok"] is False and "already ran a setup" in again["steps"]["image"]["error"]
    assert list(again["steps"]) == ["desktop", "cursor", "image"] and len(vm.launched) == n_launched   # nothing opened twice
    ok = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3,
                    allow_reused_vm=True).run(p)
    assert ok["ok"], ok


def test_app_ops_load_error_of_a_scenario_app_fails_setup(vm_world):
    """a module of one of the scenario's apps that failed to import fails the app_ops step; another app's
 error is only logged."""
    vm = FakeVM()
    vm.load_errors = {"gimp": "SyntaxError: invalid syntax"}
    vm.loaded_apps = [a for a in vm.loaded_apps if a != "gimp"]
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(
        E.plan(scenario(), vm_world))
    assert rep["ok"], rep                                   # calc's scenario: GIMP's error is not its concern
    vm2 = FakeVM()
    vm2.load_errors = {"office_calc": "SyntaxError: invalid syntax"}
    vm2.loaded_apps = [a for a in vm2.loaded_apps if a not in ("calc", "writer", "impress")]
    rep2 = E.Executor(vm2, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(
        E.plan(scenario(), vm_world))
    assert rep2["ok"] is False and "failed to load" in rep2["steps"]["app_ops"]["error"]
    assert "windows" not in rep2["steps"]


def test_app_ops_problems_rules():
    b = {"calc": "office_calc", "gimp": "gimp"}
    assert E.app_ops_problems({"apps": ["calc", "gimp"]}, b) == []
    assert "no op registered" in E.app_ops_problems({"apps": ["calc"]}, b)[0]
    got = E.app_ops_problems({"apps": ["calc", "gimp"], "missing_required": {"gimp": ["locate"]}}, b)
    assert got == ["gimp: required ops missing: locate"]


def test_site_dead_through_the_router_fails_setup(vm_world):
    """a site that answers on its port but not as http://<its main name> fails the sites step."""
    vm = FakeVM()
    vm.router_code = "502"
    p = E.plan(scenario(sites=["supplier"]), vm_world)
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(p)
    assert rep["ok"] is False and "not as http://tarnwicksupply.com" in rep["steps"]["sites"]["error"]
    # the check resolves the name as Chrome does (/etc/hosts), not a Host header to 127.0.0.1
    probe = [c for c in vm.cmds if "tarnwicksupply.com" in c and c.startswith("curl")]
    assert probe and "http://tarnwicksupply.com/" in probe[0] and "Host:" not in probe[0]


def test_clock_synced_to_the_host_without_start_clock(vm_world):
    """B12: a fresh VM's clock 0.9 s off the host's is set to the host's; a close one is left alone."""
    vm = FakeVM()
    vm.clock_offset = -0.9
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(
        E.plan(scenario(), vm_world))
    assert rep["ok"], rep
    assert list(rep["steps"])[:4] == ["desktop", "cursor", "image", "clock_sync"]
    res = rep["steps"]["clock_sync"]["result"]
    assert abs(res["before_s"] + 0.9) < 0.05 and abs(res["after_s"]) < 0.05
    assert abs(rep["clock_offset"]["offset_s"]) < 0.05
    vm2 = FakeVM()
    vm2.clock_offset = 0.1
    rep2 = E.Executor(vm2, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(
        E.plan(scenario(), vm_world))
    assert rep2["ok"] and "clock_sync" not in rep2["steps"]
    assert not any(c.startswith("sudo: date -s @") for c in vm2.cmds)


def test_site_seed_upload_leaves_the_answer_keys_on_the_host(vm_world):
    """B10, B11: ready stages and web nodes (golds, oracles, checks) never reach the VM; the seed and overlay do."""
    seed = vm_world / "data" / "sites" / "supplier"
    (seed / "ready").mkdir()
    (seed / "ready" / "gold.json").write_text("{}")
    (seed / "ready_stages.yaml").write_text("x: 1\n")
    vm = FakeVM()
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(
        E.plan(scenario(sites=["supplier"]), vm_world))
    assert rep["ok"], rep
    names = tarfile.open(fileobj=io.BytesIO(vm.files["/tmp/cuw/site_seed_supplier.tgz"])).getnames()
    assert "seed/seed.json" in names
    assert not [n for n in names if "ready" in n], names


# ------------------------------------------------------------------ loop 3: review findings and requests
def test_time_zone_set_before_the_clock(vm_world):
    """start.tz sets the VM's zone (timedatectl) before start.clock, which is local time in it."""
    p = E.plan(scenario(tz="America/Los_Angeles", clock="2026-10-19T09:30"), vm_world)
    assert p["tz"] == "America/Los_Angeles"
    vm = FakeVM()
    rep = E.Executor(vm, slot=21, world_root=vm_world, log=lambda m: None, window_wait_s=3).run(p)
    assert rep["ok"], rep
    assert list(rep["steps"])[:5] == ["desktop", "cursor", "image", "tz", "clock"] and vm.tz == "America/Los_Angeles"
    for bad in ("Mars/Olympus Mons", "../etc/passwd", "a;b", ""):
        with pytest.raises(E.SetupError, match="tz"):
            E.plan(scenario(tz=bad), vm_world)
    assert E.plan(scenario(), vm_world)["tz"] is None


class FakeRunPythonVM(FakeOpsVM):
    """/run_python as OSWorld answers it: the op's stdout in `output`; `kill` simulates the 30 s kill (HTTP 500)."""

    def __init__(self):
        super().__init__()
        self.run_python_codes, self.kill = [], False

    def run_python(self, code, timeout=35.0):
        import ast
        import json
        self.run_python_codes.append(code)
        if self.kill:
            return {"status": "error", "output": None, "error": "timeout", "_http": 500}
        req = ast.literal_eval(code.rsplit("core.run(", 1)[1].rsplit("))", 1)[0])
        rep = self.execute(["/usr/bin/python3", "-c", "x", req])
        return {"status": "success", "output": rep["output"], "error": "", "return_code": 0, "_http": 200}


def test_session_sends_tool_calls_the_agents_way(monkeypatch):
    """replays send tool calls through /run_python with the harness's lock wait, as a call does;
 /execute stays for the setup and on request; a killed call is a transport failure with an unknown effect."""
    import json
    import session as S
    monkeypatch.setattr(S, "POLL_EVERY_S", 0.01)
    s = S.VMSession(slot=28, owner="b13", log=lambda m: None)
    vm = FakeRunPythonVM()
    s.client = vm
    out = s.run([{"tool": "calc_write_range", "args": {"sheet": "S", "top_left": "A1", "tsv": "1"}},
                 {"tool": "vscode_run_in_terminal", "args": {"command": "make"}}])
    assert out[0]["ok"] and out[0]["transport"] == "run_python" and out[1]["final"]["state"] == "completed"
    sent = [json.loads(__import__("ast").literal_eval(c.rsplit("core.run(", 1)[1].rsplit("))", 1)[0]))
            for c in vm.run_python_codes]
    assert [r["op"] for r in sent][:2] == ["calc.write_range", "vscode.run_in_terminal"]
    assert all(r["lock_wait_s"] == S.LOCK_WAIT_S for r in sent)
    assert "from cuw_app_ops import core" in vm.run_python_codes[0]
    n = len(vm.run_python_codes)
    assert s.run([{"tool": "calc_write_range", "args": {}}], transport="execute")[0]["transport"] == "execute"
    assert len(vm.run_python_codes) == n                       # /execute, not /run_python
    s.snapshot("calc")
    assert len(vm.run_python_codes) == n                       # the checker's snapshot goes through /execute
    vm.kill = True
    dead = s.op("calc.write_range", {})
    assert dead["ok"] is False and dead["error"]["code"] == "transport" and dead["effect"] == "unknown"
    with pytest.raises(ValueError):
        s.op("calc.write_range", {}, transport="carrier pigeon")
