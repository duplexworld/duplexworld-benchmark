# offline tests of the VM image tooling: INI editing, the site router, the image spec, the VM scripts
"""The image tooling without a VM: the INI editor, the site router on loopback ports, the image spec's consistency with
the setup executor, the build step rendering, and the shell scripts' syntax and argument checks."""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

WORLD = Path(__file__).resolve().parents[1]
PROV = WORLD / "src" / "vm" / "provision"
sys.path.insert(0, str(PROV))
sys.path.insert(0, str(WORLD / "src" / "vm" / "setup"))
import build_image  # noqa: E402
import executor  # noqa: E402
import ini_set  # noqa: E402
import site_router  # noqa: E402


# ------------------------------------------------------------------ ini_set
def test_ini_set_keeps_root_keys_and_other_lines():
    text = "PrefsVersion=1.1.1r1\nTEST=1\n[GUI]\nShowSplashScreen=1\nOther=x\n\n[Window]\nX=1\n"
    out = ini_set.set_keys(text, [("GUI", "ShowSplashScreen", "0"), ("GUI", "NewKey", "y"),
                                  ("", "TEST", "2"), ("Module", "mod-script-pipe", "1")])
    lines = out.splitlines()
    assert lines[:2] == ["PrefsVersion=1.1.1r1", "TEST=2"]
    gui = lines.index("[GUI]")
    assert lines[gui + 1:gui + 4] == ["ShowSplashScreen=0", "Other=x", "NewKey=y"]
    assert lines[gui + 4] == ""               # the new key went before the blank line that ends the section
    assert lines[-2:] == ["[Module]", "mod-script-pipe=1"]
    assert "[Window]" in lines and "X=1" in lines


def test_ini_set_cli(tmp_path):
    f = tmp_path / "sub" / "Shotcut.conf"
    assert ini_set.main([str(f), "General", "askUpgradeAutomatic", "false"]) == 0
    assert ini_set.main([str(f), "General", "askUpgradeAutomatic", "true", "General", "x", "1"]) == 0
    assert f.read_text() == "[General]\naskUpgradeAutomatic=true\nx=1\n"
    assert ini_set.main([str(f), "General", "only-two"]) == 2


# ------------------------------------------------------------------ site router
class Echo(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.dumps({"host": self.headers.get("Host"), "path": self.path, "method": self.command,
                           "body": self.rfile.read(n).decode() if n else "",
                           "xff": self.headers.get("X-Forwarded-Host")}).encode()
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "sid=abc")
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _reply


@pytest.fixture
def router(tmp_path):
    backend = ThreadingHTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=backend.serve_forever, daemon=True).start()
    dead = ThreadingHTTPServer(("127.0.0.1", 0), Echo)
    dead_port = dead.server_address[1]
    dead.server_close()                       # a port nobody listens on
    cfg = tmp_path / "routes.json"
    cfg.write_text(json.dumps({"port": 0, "routes": {"supplier.test": backend.server_address[1],
                                                     "crm.test": dead_port}}))
    srv = site_router.serve(str(cfg), port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], cfg, backend.server_address[1]
    srv.shutdown()
    backend.shutdown()


def fetch(port, host, path="/", data=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=data, headers={"Host": host})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_router_forwards_by_host(router):
    port, _, _ = router
    code, body, headers = fetch(port, "supplier.test:80", "/catalog?page=2")
    assert code == 201 and headers.get("Set-Cookie") == "sid=abc"
    got = json.loads(body)
    assert got["host"] == "supplier.test:80" and got["path"] == "/catalog?page=2" and got["xff"] == "supplier.test:80"
    code, body, _ = fetch(port, "SUPPLIER.TEST", "/quote", data=b"sku=LS-100&qty=3")
    assert code == 201 and json.loads(body)["method"] == "POST" and json.loads(body)["body"] == "sku=LS-100&qty=3"


def test_router_refuses_state_and_unknown(router):
    port, _, _ = router
    assert fetch(port, "supplier.test", "/__state/orders")[0] == 404
    assert fetch(port, "supplier.test", "/__state")[0] == 404
    assert fetch(port, "supplier.test", "/__statement")[0] == 201      # only the prefix as a path segment
    code, body, _ = fetch(port, "nosuch.test")
    assert code == 502 and b"No site answers" in body
    code, body, _ = fetch(port, "crm.test")
    assert code == 502 and b"not running" in body


def test_router_rereads_routes(router):
    port, cfg, backend_port = router
    assert fetch(port, "intranet.test")[0] == 502
    time.sleep(0.05)
    cfg.write_text(json.dumps({"routes": {"intranet.test": backend_port}, "block_prefixes": []}))
    os.utime(cfg, (time.time() + 5, time.time() + 5))  # a sure mtime change
    assert fetch(port, "intranet.test")[0] == 201
    assert fetch(port, "intranet.test", "/__state/x")[0] == 201          # block list replaced by the file's


def test_host_name():
    assert site_router.host_name("Supplier.Test:80") == "supplier.test"
    assert site_router.host_name(None) == ""
    assert site_router.host_name("[::1]:8080") == "[::1]"


# ------------------------------------------------------------------ the image spec
def test_image_spec_consistent_with_executor_and_world():
    spec = build_image.load_spec()
    assert spec["disk"].endswith(".qcow2") and spec["base"].endswith("Ubuntu.qcow2")
    names = spec["hosts"]["127.0.0.1"]
    world = yaml.safe_load((WORLD / "config" / "world.yaml").read_text())
    assert set(names) <= {"%s.test" % s for s in world["sites"]}   # further sites get their names at setup
    # the image routes its four .test names; the executor adds further sites and names at setup (SITE_HOSTS)
    assert spec["sites"]["ports"].items() <= {"%s.test" % k: v for k, v in executor.SITE_PORTS.items()}.items()
    assert spec["sites"]["root"] == executor.SITES_ROOT
    studio = set(spec["apt"]["install"]["studio"])
    assert {"handbrake", "handbrake-cli"} <= studio
    # Shotcut and Audacity are the bundles the backends are written for, and the apt versions are purged
    assert not {"shotcut", "audacity"} & studio and {"shotcut", "audacity"} <= set(spec["apt"]["purge"])
    # apt's melt purged too (Shotcut's bundle brings its own), never both installed and purged
    assert "melt" in spec["apt"]["purge"] and not set(spec["apt"]["purge"]) & {
        p for g in spec["apt"]["install"].values() for p in g}
    for name in ("shotcut", "audacity"):
        b = spec["bundles"][name]
        assert len(b["sha256"]) == 64 and b["launcher"] == "/usr/local/bin/" + name and b["exe"].startswith(b["dest"])
    assert spec["bundles"]["shotcut"]["exe"] == "/opt/shotcut/Shotcut.app/shotcut"   # app_ops shotcut's SHOTCUT_DIR
    assert spec["bundles"]["audacity"]["dest"] == "/opt/audacity"                     # test image layout
    assert spec["backing"] is None and spec["disk"] == "cuw.qcow2"
    # python3.10-venv from local debs, the project venv (offline, hash pinned), git identity, session checks
    assert spec["version"] == "cuw-vm" and spec["venv"]["path"] == "/opt/cuw/venvs/dev"
    assert set(build_image.lock_hashes(PROV / spec["venv"]["lock"])) >= {"torch==2.14.1+cpu", "pandas==2.3.3"}
    assert any(f.startswith("python3.10-venv_3.10.12-1~22.04.3") for f in spec["local_debs"]["files"])
    assert spec["git"] == {"user.name": "user", "user.email": "user@example.com"}
    assert spec["audio"]["monitor_source"] == "auto_null.monitor" and spec["user_session"]["linger"] is False
    # GIMP keeps a file's colour profile, Chrome offers to save nothing, an empty download list (
    # the owner); /etc/cuw-image is written by finalize
    assert spec["gimp"]["gimprc"] == {"color-profile-policy": "keep"}
    assert spec["chrome"]["prefs"] == {"autofill.profile_enabled": False, "autofill.credit_card_enabled": False,
                                       "credentials_enable_service": False, "profile.password_manager_enabled": False}
    assert spec["chrome"]["clear_downloads"] is True
    assert build_image.IMAGE_MARKER == "/etc/cuw-image"
    # Audacity import answers and ghb .mp4 preference are in the image
    assert spec["audacity"]["settings"] == {"FileFormats/MusicFileImportSettingChoice": "No",
                                            "FileFormats/MusicFileImportOnExistingProjectSettingChoice": "DoNothing"}
    assert spec["handbrake"]["preferences"] == {"UseM4v": False}
    # Chrome's own update chip kept off the screen by wrappers first on PATH
    assert spec["chrome"]["wrappers"] == ["google-chrome", "google-chrome-stable"]
    assert spec["chrome"]["flags"] == ["--simulate-outdated-no-au=Tue, 31 Dec 2099 23:59:59 GMT"]
    assert "google-chrome-stable" in spec["apt"]["hold"] and "code" in spec["apt"]["hold"]
    # pygame for ide_multi_1's game, VS Code quiet keys, Shotcut's timeline keys and the Notes layout
    assert "python3-pygame" in spec["apt"]["install"]["ide"]
    assert spec["vscode"]["settings"] == {"update.mode": "none", "extensions.ignoreRecommendations": True,
                                          "git.autofetch": False}
    assert spec["vscode"]["global_state"]["vscode.git"] == {"autofetch.didInformUser": True}
    assert spec["shotcut"]["settings"] == {"timeline/waveforms": "true", "timeline/thumbnails": "true"}
    assert spec["shotcut"]["layouts"]["notes"] == executor.SHOTCUT_NOTES_LAYOUT
    assert callable(build_image.cmd_layouts)


def test_render_adopts_bundles_the_backing_disk_has(tmp_path):
    spec = {"backing": "cuw-base.qcow2",
            "bundles": {"kit_dir": "/k", "shotcut": {"file": "s.txz", "sha256": "a" * 64},
                        "audacity": {"file": "a.AppImage", "sha256": "b" * 64}}}
    assert build_image.render_spec(spec, tmp_path)["bundles"]["shotcut"].get("adopt") is None   # no manifest
    (tmp_path / "cuw-base.qcow2.manifest.json").write_text(json.dumps({"spec": {"bundles": {
        "kit_dir": "/k", "shotcut": {"file": "s.txz", "sha256": "a" * 64},
        "audacity": {"file": "a.AppImage", "sha256": "c" * 64}}}}))
    r = build_image.render_spec(spec, tmp_path)
    assert r["bundles"]["shotcut"]["adopt"] is True          # same file and sha256: kept from the backing disk
    assert "adopt" not in r["bundles"]["audacity"]            # another sha256: unpacked again
    assert "adopt" not in spec["bundles"]["shotcut"]           # the loaded spec is not changed
    (tmp_path / "x").write_bytes(b"1")
    files = build_image.bundle_files({"bundles": dict(r["bundles"], kit_dir=str(tmp_path),
                                                      audacity={"file": "x", "sha256": "0" * 64})})
    assert [n for n, _, _ in files] == ["audacity"]           # an adopted bundle is never uploaded
    no_backing = build_image.render_spec(dict(spec, backing=None), tmp_path)
    assert "adopt" not in no_backing["bundles"]["shotcut"]


def test_provision_root_installs_every_apt_group_and_keeps_bundles():
    src = (PROV / "provision_root.sh").read_text()
    assert "a['install'].values()" in src                       # a new group (ide) needs no script change
    assert ".cuw_bundle_sha256" in src and "spec_or False bundles" in src
    assert "== step layouts_dir" in src


def test_apt_installs_are_pinned_to_the_measured_versions(tmp_path):
    """every package under apt.install has a version in apt.versions (measured on cuw), and
 provision_root.sh asks apt for name=version."""
    spec = build_image.load_spec()
    names = [p for g in spec["apt"]["install"].values() for p in g]
    vers = spec["apt"].get("versions") or {}
    assert sorted(vers) == sorted(names), set(names) ^ set(vers)
    src = (PROV / "provision_root.sh").read_text()
    line = next(ln for ln in src.splitlines() if ln.startswith('PKGS="$(/usr/bin/python3 -c'))
    code = line.split('-c "', 1)[1].rsplit('")"', 1)[0].replace("$SPEC", str(tmp_path / "spec.json"))
    (tmp_path / "spec.json").write_text(json.dumps({"apt": {"install": {"a": ["xdotool", "fonts-lato"]},
                                                            "versions": {"xdotool": "1:3.20160805.1-4"}}}))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()
    assert out == ["xdotool=1:3.20160805.1-4", "fonts-lato"]


def test_provision_user_quiet_steps(tmp_path):
    """Run provision_user.sh's vscode_quiet Python on a copy of OSWorld-like files."""
    src = (PROV / "provision_user.sh").read_text()
    body = _user_step_python(src, "vscode_quiet")
    home = tmp_path / "home"
    user = home / ".config" / "Code" / "User"
    (user / "globalStorage").mkdir(parents=True)
    (user / "settings.json").write_text(json.dumps({"security.workspace.trust.enabled": False}))
    import sqlite3
    con = sqlite3.connect(str(user / "globalStorage" / "state.vscdb"))
    con.execute("CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)")
    con.execute("INSERT INTO ItemTable VALUES ('vscode.git', '{\"keep\": 1}')")
    con.commit()
    con.close()
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(build_image.render_spec(build_image.load_spec())))
    script = tmp_path / "q.py"
    script.write_text(body)
    r = subprocess.run([sys.executable, str(script), str(spec)], capture_output=True, text=True,
                       env=dict(os.environ, HOME=str(home)), timeout=30)
    assert r.returncode == 0, r.stderr
    data = json.loads((user / "settings.json").read_text())
    assert data["security.workspace.trust.enabled"] is False and data["update.mode"] == "none"
    assert data["extensions.ignoreRecommendations"] is True and data["git.autofetch"] is False
    con = sqlite3.connect(str(user / "globalStorage" / "state.vscdb"))
    v = json.loads(con.execute("SELECT value FROM ItemTable WHERE key='vscode.git'").fetchone()[0])
    assert v == {"keep": 1, "autofetch.didInformUser": True}
    assert "timeline" in src and "$(/usr/bin/python3 -c" in src


def _user_step_python(src, step):
    """The Python heredoc inside provision_user.sh's step `step`."""
    part = src.split('echo "== step %s"' % step, 1)[1].split('echo "== step', 1)[0]
    return part.split("/usr/bin/python3 - \"$SPEC\" <<'PY'\n", 1)[1].split("\nPY\n", 1)[0]


@pytest.mark.parametrize("before", [None, {"Preferences": {"UseM4v": True, "destination_dir": "/x"}, "Other": 1}])
def test_provision_user_handbrake_step(tmp_path, before):
    """provision_user.sh's handbrake step merges UseM4v off into ghb's preferences, keeping everything else."""
    body = _user_step_python((PROV / "provision_user.sh").read_text(), "handbrake")
    home = tmp_path / "home"
    prefs = home / ".config" / "ghb" / "preferences.json"
    if before is not None:
        prefs.parent.mkdir(parents=True)
        prefs.write_text(json.dumps(before))
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(build_image.render_spec(build_image.load_spec())))
    script = tmp_path / "h.py"
    script.write_text(body)
    r = subprocess.run([sys.executable, str(script), str(spec)], capture_output=True, text=True,
                       env=dict(os.environ, HOME=str(home)), timeout=30)
    assert r.returncode == 0, r.stderr
    doc = json.loads(prefs.read_text())
    assert doc["Preferences"]["UseM4v"] is False
    if before is not None:
        assert doc["Preferences"]["destination_dir"] == "/x" and doc["Other"] == 1


def test_provision_user_audacity_spec_keys(tmp_path):
    """the audacity step turns the spec's section/key settings into ini_set.py arguments."""
    src = (PROV / "provision_user.sh").read_text()
    part = src.split('echo "== step audacity"', 1)[1].split('echo "== step', 1)[0]
    code = part.split('aud_keys="$(/usr/bin/python3 -c "', 1)[1].split('")"', 1)[0]
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(build_image.render_spec(build_image.load_spec())))
    r = subprocess.run([sys.executable, "-c", code.replace("$SPEC", str(spec))], capture_output=True, text=True,
                       timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["FileFormats", "MusicFileImportOnExistingProjectSettingChoice", "DoNothing",
                                "FileFormats", "MusicFileImportSettingChoice", "No"]
    cfg = tmp_path / "audacity.cfg"
    cfg.write_text("[FileFormats]\nCopyOrEditUncompressedData=edit\n")
    assert ini_set.main([str(cfg)] + r.stdout.split()) == 0
    text = cfg.read_text()
    assert "MusicFileImportSettingChoice=No" in text and "CopyOrEditUncompressedData=edit" in text


def test_firstrun_apps_are_studio_apps():
    apps = yaml.safe_load((WORLD / "config" / "apps.yaml").read_text())["apps"]
    for app in build_image.FIRSTRUN:
        assert app in apps and apps[app]["family"] == "studio"


# ------------------------------------------------------------------ shell scripts
SCRIPTS = [WORLD / "scripts" / "vm_up.sh", WORLD / "scripts" / "vm_down.sh", WORLD / "scripts" / "vm_list.sh",
           PROV / "provision_root.sh", PROV / "provision_user.sh"]


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_shell_syntax(path):
    r = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("args,code,msg", [
    (["5"], 2, "SLOT must be 21 to 29"), (["30"], 2, "SLOT must be 21 to 29"), (["abc"], 2, "must be a number"),
    (["21", "--bogus"], 2, "unknown argument"), (["21", "--owner", "a b"], 2, "--owner must be"),
    (["21", "--owner", "me", "--disk", "../x.qcow2"], 2, "file name under"),
])
def test_vm_up_refuses_bad_arguments(args, code, msg):
    env = dict(os.environ, DOCKER_HOST="unix:///nonexistent.sock", CUW_LOCK_DIR="/nonexistent-never-used")
    env.pop("CUW_AGENT", None)
    r = subprocess.run(["bash", str(WORLD / "scripts" / "vm_up.sh"), *args], capture_output=True, text=True,
                       env=env, timeout=30)
    assert r.returncode == code and msg in r.stderr, r.stderr


def test_vm_up_takes_any_owner_name_and_warns_on_an_unpinned_runtime():
    """Any owner name passes the owner rule (they fail later, at the missing disk dir); CUW_VM_IMAGE warns."""
    for owner in ("me", "alice", "Bob.2"):
        env = dict(os.environ, DOCKER_HOST="unix:///nonexistent.sock", CUW_LOCK_DIR="/nonexistent-never-used",
                   CUW_VM_DIR="/nonexistent-vm-dir", CUW_VM_IMAGE="someone/else:latest")
        r = subprocess.run(["bash", str(WORLD / "scripts" / "vm_up.sh"), "21", "--owner", owner], capture_output=True,
                           text=True, env=env, timeout=30)
        assert r.returncode == 2 and "must be an agent id" not in r.stderr and "no --disk" in r.stderr, r.stderr
        assert "WARNING: CUW_VM_IMAGE replaces the pinned runtime" in r.stderr


@pytest.mark.parametrize("args,msg", [(["9"], "SLOT must be 21 to 29"), (["21", "--what"], "unknown argument")])
def test_vm_down_refuses_bad_arguments(args, msg):
    env = dict(os.environ, DOCKER_HOST="unix:///nonexistent.sock")
    r = subprocess.run(["bash", str(WORLD / "scripts" / "vm_down.sh"), *args], capture_output=True, text=True,
                       env=env, timeout=30)
    assert r.returncode == 2 and msg in r.stderr, r.stderr


def test_no_dash_punctuation_in_my_files():
    """House style: no em or en dashes, no double hyphen as punctuation (a CLI flag such as --fresh is fine)."""
    import re
    mine = SCRIPTS + [WORLD / "scripts" / "vm_smoke.py", WORLD / "docs" / "VM.md"] + sorted(PROV.glob("*")) + sorted(
        (WORLD / "src" / "vm" / "setup").glob("*.py")) + sorted(Path(__file__).parent.glob("test_vm_*.py"))
    for p in mine:
        if not p.is_file() or p.suffix not in (".py", ".sh", ".md", ".yaml"):
            continue
        text = p.read_text(encoding="utf-8")
        assert chr(0x2014) not in text and chr(0x2013) not in text, p   # em dash, en dash
        for ln in text.splitlines():
            if "set -- " in ln or "xdotool type" in ln:
                continue   # shell syntax (the end of options), not punctuation
            for m in re.finditer(r"(?<![\w-])-{2}(?![\w-])", ln):
                pytest.fail("%s: a double hyphen as punctuation: %s" % (p.name, ln.strip()))


# ------------------------------------------------------------------ bundles
def shotcut_launcher_text(exe: str) -> str:
    """The Shotcut launcher provision_root.sh writes, with $exe filled in as bash would fill it."""
    src = (PROV / "provision_root.sh").read_text()
    body = src.split('cat > "$launcher" <<SH\n', 1)[1].split("\nSH\n", 1)[0]
    body = body.replace("$dest", "/opt/shotcut").replace("$exe", exe)
    return body.replace("\\$", "$") + "\n"


def test_shotcut_launcher_makes_relative_files_absolute(tmp_path):
    fake = tmp_path / "fake_shotcut"
    fake.write_text('#!/bin/sh\necho "A11Y=$QT_LINUX_ACCESSIBILITY_ALWAYS_ON"\nfor a in "$@"; do echo "ARG=$a"; done\n')
    fake.chmod(0o755)
    launcher = tmp_path / "shotcut"
    launcher.write_text(shotcut_launcher_text(str(fake)))
    launcher.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    (work / "my cut.mlt").write_text("<mlt/>")
    r = subprocess.run([str(launcher), "my cut.mlt", "/abs/x.mp4", "--flag", "missing.mlt"], cwd=str(work),
                       capture_output=True, text=True, timeout=10)
    lines = r.stdout.splitlines()
    assert lines[0] == "A11Y=1"
    assert lines[1:] == ["ARG=--noupgrade", "ARG=%s" % (work / "my cut.mlt"), "ARG=/abs/x.mp4", "ARG=--flag",
                         "ARG=missing.mlt"]


def test_bundle_files_and_kit(tmp_path):
    spec = {"bundles": {"kit_dir": str(tmp_path), "a": {"file": "a.txz", "sha256": "0" * 64}}}
    with pytest.raises(SystemExit, match="missing"):
        build_image.bundle_files(spec)
    (tmp_path / "a.txz").write_bytes(b"x")
    assert build_image.bundle_files(spec) == [("a", tmp_path / "a.txz", "0" * 64)]


def test_firstrun_close_patterns_never_match_their_own_shell():
    """pkill -f PATTERN must not match the bash -c that runs it: every pattern carries the [x] bracket trick."""
    import re
    for app, spec in build_image.FIRSTRUN.items():
        pat = spec["proc"]
        assert re.match(r"^.*\[\w\].*$", pat), (app, pat)
        assert not re.search(pat, "bash -c pkill -f %s || true" % pat), (app, pat)


def test_chrome_wrappers_pass_the_switch_and_every_argument(tmp_path):
    """Run provision_root.sh's chrome_wrappers Python against a fake /usr/bin, then the wrapper it writes."""
    src = (PROV / "provision_root.sh").read_text()
    body = src.split('echo "== step chrome_wrappers"', 1)[1].split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    fake_bin, out_bin = tmp_path / "usr_bin", tmp_path / "usr_local_bin"
    fake_bin.mkdir()
    out_bin.mkdir()
    real = fake_bin / "google-chrome"
    real.write_text('#!/bin/sh\nfor a in "$@"; do echo "ARG=$a"; done\n')
    real.chmod(0o755)
    body = body.replace('"/usr/bin/" + name', repr(str(fake_bin) + "/") + " + name").replace(
        '"/usr/local/bin/" + name', repr(str(out_bin) + "/") + " + name")
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"chrome": {"wrappers": ["google-chrome"],
                                           "flags": build_image.load_spec()["chrome"]["flags"]}}))
    (tmp_path / "w.py").write_text(body)
    r = subprocess.run([sys.executable, str(tmp_path / "w.py"), str(spec)], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    r = subprocess.run([str(out_bin / "google-chrome"), "--remote-debugging-port=1337", "http://a.test/x y"],
                       capture_output=True, text=True, timeout=20)
    assert r.stdout.splitlines() == ["ARG=--simulate-outdated-no-au=Tue, 31 Dec 2099 23:59:59 GMT",
                                     "ARG=--remote-debugging-port=1337", "ARG=http://a.test/x y"]
    spec.write_text(json.dumps({"chrome": {"wrappers": ["google-chrome-beta"], "flags": []}}))
    r = subprocess.run([sys.executable, str(tmp_path / "w.py"), str(spec)], capture_output=True, text=True, timeout=20)
    assert r.returncode != 0 and "missing" in r.stderr


# ------------------------------------------------------------------ vm_smoke helpers (image checks, clock gate)
def _smoke_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("cuw_vm_smoke", WORLD / "scripts" / "vm_smoke.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_smoke_ini_has():
    m = _smoke_module()
    text = "Top=1\n[FileFormats]\nMusicFileImportSettingChoice=No\n[Other]\nMusicFileImportSettingChoice=Yes\n"
    assert m.ini_has(text, "FileFormats", "MusicFileImportSettingChoice", "No")
    assert not m.ini_has(text, "Other", "MusicFileImportSettingChoice", "No")
    assert not m.ini_has(text, "FileFormats", "Missing", "No")


class _ClockVM:
    def __init__(self, offset, out=None):
        self.offset, self.out = offset, out

    def sh(self, script, timeout=130.0):
        assert script == "date +%s.%N"
        return {"output": self.out if self.out is not None else "%.9f\n" % (time.time() + self.offset)}


def test_smoke_clock_skew():
    m = _smoke_module()
    assert abs(m.clock_skew(_ClockVM(0.0))) < 0.2
    assert 4.5 < m.clock_skew(_ClockVM(5.0)) < 5.5
    assert m.clock_skew(_ClockVM(0.0, out="not a number")) is None
