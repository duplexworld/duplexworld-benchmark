# host-side builder of the ComputerUseWorld VM disk: provision a slot booted with --provision, probe it, freeze it.
"""Build the ComputerUseWorld VM disk (docs/VM.md, "Building the image").

Plain words: start from OSWorld's Ubuntu disk, add the video apps, fonts, the local site names and the switches that
let our tools drive each app, check every app opens cleanly, then seal the disk so every later VM starts from it.

Steps (each a subcommand; `all` runs render to finalize in order, after `create` and vm_up.sh --provision):
 create make the spec's disk: an empty qcow2 overlay on its backing disk (qemu-img in a throwaway container)
 render image_spec.yaml -> spec.json (what provision_root.sh reads)
 provision upload the kit, run provision_root.sh as root and provision_user.sh as the user (logs kept)
 firstrun open each Studio app once: screenshot, window class, live-control check, then close it
 layouts save app layouts the setup executor can put in place (Shotcut with its Notes panel shown)
 facts run vm_facts.py in the VM and save its JSON
 finalize write /etc/cuw/manifest.json, power the guest off cleanly, freeze the disk, point CURRENT at it
 (--keep-current: leave CURRENT alone until the smoke test and the tests passed on the new disk)

The VM must be up at the slot in provision mode first: scripts/vm_up.sh 21 --disk cuw.qcow2 --provision --owner b09
Run with the tau2av python: $PY src/vm/provision/build_image.py all --slot 21
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import yaml

HERE = Path(__file__).resolve().parent
WORLD = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / "setup"))
from vmclient import VMClient, parse_json_line, slot_ports, slot_url  # noqa: E402

HARNESS = WORLD.parents[1] / "harness"
OSWORLD_PYXCURSOR = HARNESS / "third_party" / "OSWorld" / "desktop_env" / "server" / "pyxcursor.py"
OUT_ROOT = Path(os.environ.get("CUW_B09_OUT", "var/cuw/b09"))
VM_KIT = "/tmp/cuw/provision"
DOCKER_HOST = os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock")
# OSWorld's VM runtime, pinned by digest as scripts/vm_up.sh pins it (qemu-img for `create` comes from it)
VM_IMAGE = os.environ.get("CUW_VM_IMAGE", "happysixd/osworld-docker@sha256:"
                          "0e6497a9295647cf05bf2b2af522fdd79bdeba2737595259cab310a3bcf6baa9")
IMAGE_MARKER = "/etc/cuw-image"   # one line, the disk's name

# the Studio apps opened once by `firstrun`: launch argv, a WM_CLASS fragment (wmctrl -lx, lower case), the
# live-control channel app_ping.py checks (None: the window is the check), and the process pattern that closes it
FIRSTRUN = {
    "shotcut": {"argv": ["/usr/local/bin/shotcut"], "wm_class": "shotcut", "ping": None,
                "proc": "[S]hotcut.app/bin/shotcut"},
    "audacity": {"argv": ["/usr/local/bin/audacity"], "wm_class": "audacity", "ping": "audacity",
                 "proc": "[o]pt/audacity/bin/"},
    "handbrake": {"argv": ["ghb"], "wm_class": "ghb", "ping": None, "proc": "[g]hb"},
    "gimp": {"argv": ["/usr/local/bin/cuw-gimp"], "wm_class": "gimp", "ping": "scriptfu", "proc": "[g]imp"},
    "vlc": {"argv": ["vlc"], "wm_class": "vlc", "ping": "vlc", "proc": "[v]lc"},
}
APP_PING = HERE.parent / "setup" / "app_ping.py"


def load_spec(path: Path = HERE / "image_spec.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def vm_images_dir() -> Path:
    return Path(os.environ.get("CUW_VM_DIR", "var/vm"))


def backing_bundles(spec: dict, vdir: Optional[Path] = None) -> dict:
    """{bundle: {file, sha256}} that the backing disk's manifest says it was built with ({} for the base or when
 the backing disk has no manifest)."""
    backing = spec.get("backing")
    if not backing:
        return {}
    p = (vdir or vm_images_dir()) / (Path(backing).name + ".manifest.json")
    if not p.is_file():
        return {}
    b = ((json.loads(p.read_text(encoding="utf-8")).get("spec") or {}).get("bundles") or {})
    return {k: {"file": v.get("file"), "sha256": v.get("sha256")} for k, v in b.items() if isinstance(v, dict)}


def render_spec(spec: dict, vdir: Optional[Path] = None) -> dict:
    """The JSON the VM-side script reads: the YAML as is, every value plain JSON, plus `adopt: true` on each bundle
 the backing disk already has unpacked from the same file and sha256 (it is then kept, not unpacked again)."""
    out = json.loads(json.dumps(spec))
    have = backing_bundles(out, vdir)
    for name, v in (out.get("bundles") or {}).items():
        if isinstance(v, dict) and have.get(name) == {"file": v.get("file"), "sha256": v.get("sha256")}:
            v["adopt"] = True
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def save(name: str, obj) -> Path:
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    p = OUT_ROOT / name
    p.write_text(json.dumps(obj, indent=1, sort_keys=True), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------------------------------- steps
def cmd_create(c, a) -> dict:
    """The spec's disk as an empty overlay of `backing` (default: the base). Refuses to overwrite a disk."""
    spec = load_spec()
    vm_dir = Path(os.environ.get("CUW_VM_DIR", "var/vm"))
    disk = vm_dir / spec["disk"]
    backing = spec.get("backing") or spec["base"]
    if not backing.startswith("/"):
        backing = str(vm_dir / backing)
    if disk.exists():
        raise SystemExit("create: %s exists; a new image version needs a new disk name in image_spec.yaml" % disk)
    if not Path(backing).exists():
        raise SystemExit("create: no backing disk %s" % backing)
    mounts = ["-v", "%s:%s:ro" % (spec["base"], spec["base"]), "-v", "%s:%s" % (vm_dir, vm_dir)]
    docker("run", "--rm", "--name", "cuw-qemuimg", "--label", "cuw=1", "--user", "%d:%d" % (os.getuid(), os.getgid()),
           "--entrypoint", "qemu-img", *mounts, VM_IMAGE,
           "create", "-q", "-f", "qcow2", "-b", backing, "-F", "qcow2", str(disk))
    print("create: %s on %s" % (disk, backing))
    return {"disk": str(disk), "backing": backing}


def cmd_render(c: VMClient, a) -> dict:
    spec = render_spec(load_spec())
    p = save("spec.json", spec)
    print("render: %s" % p)
    return spec


def bundle_files(spec: dict) -> list[tuple[str, Path, str]]:
    """(name, host file, pinned sha256) of each portable bundle in the spec; raises if a file is missing."""
    b = spec.get("bundles") or {}
    kit = Path(b.get("kit_dir") or "var/vm/kit")
    out = []
    for name, v in b.items():
        if not isinstance(v, dict) or v.get("adopt"):
            continue
        p = kit / v["file"]
        if not p.is_file():
            raise SystemExit("bundle %s: %s is missing" % (name, p))
        out.append((name, p, v["sha256"]))
    return out


def local_deb_files(spec: dict) -> list[tuple[Path, str]]:
    """(host file, pinned sha256) of each .deb under local_debs; raises if a file is missing."""
    d = spec.get("local_debs") or {}
    kit = Path(d.get("kit_dir") or ".")
    out = []
    for name, want in sorted((d.get("files") or {}).items()):
        p = kit / name
        if not p.is_file():
            raise SystemExit("local_debs: %s is missing" % p)
        out.append((p, want))
    return out


def lock_hashes(lock: Path) -> dict[str, str]:
    """{name==version: sha256} of a pip lock file with one --hash per line (venv_dev.lock)."""
    out = {}
    for ln in lock.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#") and "--hash=sha256:" in ln:
            req, h = ln.split("--hash=sha256:", 1)
            out[req.strip()] = h.strip()
    return out


def wheel_files(spec: dict) -> list[tuple[Path, str]]:
    """(wheel, sha256) for every line of the venv lock: each wheel must be in the wheelhouse with the pinned hash's
 name==version; raises when the wheelhouse misses one (an offline install would fail inside the VM)."""
    v = spec.get("venv") or {}
    if not v:
        return []
    want = lock_hashes(HERE / v["lock"])
    have = {}
    for p in sorted(Path(v["wheelhouse"]).glob("*.whl")):
        name, ver = p.name.split("-")[:2]
        have["%s==%s" % (name.replace("_", "-").replace(".", "-").lower(), ver)] = p
    missing = sorted(set(want) - set(have))
    if missing:
        raise SystemExit("venv: the wheelhouse %s lacks %s" % (v["wheelhouse"], ", ".join(missing)))
    return [(have[k], want[k]) for k in sorted(want)]


def upload_kit(c: VMClient, spec: dict) -> None:
    c.upload_bytes(json.dumps(spec).encode(), VM_KIT + "/spec.json")
    for name in ("provision_root.sh", "provision_user.sh", "site_router.py", "vm_facts.py", "ini_set.py",
                 "shotcut_layout.py"):
        c.upload(str(HERE / name), "%s/%s" % (VM_KIT, name))
    # the local .debs and the venv's wheelhouse with its lock; each file's sha256 checked here, and again by
    # dpkg (the debs) and pip --require-hashes (the wheels) inside the VM
    for path, want in local_deb_files(spec):
        got = sha256_file(path)
        if got != want:
            raise SystemExit("local_debs: %s has sha256 %s, the spec pins %s" % (path, got, want))
        c.upload(str(path), "%s/debs/%s" % (VM_KIT, path.name))
    wheels = wheel_files(spec)
    if wheels:
        c.upload(str(HERE / spec["venv"]["lock"]), "%s/%s" % (VM_KIT, spec["venv"]["lock"]))
        for path, want in wheels:
            got = sha256_file(path)
            if got != want:
                raise SystemExit("venv: %s has sha256 %s, the lock pins %s" % (path, got, want))
            c.upload(str(path), "%s/wheels/%s" % (VM_KIT, path.name), timeout=900)
        print("upload_kit: %d wheels (%d MB)" % (len(wheels), sum(p.stat().st_size for p, _ in wheels) >> 20))
    if OSWORLD_PYXCURSOR.exists():
        c.upload(str(OSWORLD_PYXCURSOR), VM_KIT + "/pyxcursor.py")
    for name, path, want in bundle_files(spec):
        got = sha256_file(path)
        if got != want:
            raise SystemExit("bundle %s: %s has sha256 %s, the spec pins %s" % (name, path, got, want))
        c.upload(str(path), "%s/bundles/%s" % (VM_KIT, path.name), timeout=900)
        print("upload_kit: bundle %s (%d MB)" % (name, path.stat().st_size >> 20))


def restart_server(c: VMClient, wait_s: float = 90.0) -> bool:
    """Restart the OSWorld server (systemd brings it back). Kills every process the server launched."""
    try:
        c.sudo("sleep 0.5; systemctl restart osworld.service", timeout=5)
    except Exception:  # noqa: BLE001 - the connection drops while the server restarts
        pass
    t0 = time.time()
    time.sleep(2)
    while time.time() - t0 < wait_s:
        if c.alive(timeout=5):
            return True
        time.sleep(1)
    return False


def cmd_provision(c: VMClient, a) -> dict:
    spec = render_spec(load_spec())
    upload_kit(c, spec)
    res = {"at": now()}
    poll = (lambda s: print("  ... %.0fs" % s, flush=True)) if a.verbose else None
    r = c.run_bg("bash %s/provision_root.sh %s/spec.json" % (VM_KIT, VM_KIT), "prov_root", timeout_s=3600,
                 as_root=True, poll_s=10, on_poll=poll)
    res["root"] = r
    print("provision_root: rc=%s in %ss" % (r["rc"], r["s"]))
    if r["rc"] != 0:
        print(r["log_tail"][-4000:])
        save("provision.json", res)
        raise SystemExit(5)
    u = c.run_bg("bash %s/provision_user.sh" % VM_KIT, "prov_user", timeout_s=600)
    res["user"] = u
    print("provision_user: rc=%s in %ss" % (u["rc"], u["s"]))
    if u["rc"] != 0:
        print(u["log_tail"][-4000:])
        save("provision.json", res)
        raise SystemExit(5)
    res["server_restarted"] = restart_server(c)
    res["pyxcursor_sha256"] = c.sha256("/home/user/server/pyxcursor.py")
    save("provision.json", res)
    return res


# user config that firstrun's app starts would change: saved before and put back after, byte for byte. GIMP's and
# VLC's are OSWorld's (an OSWorld GIMP or VLC task starts from exactly OSWorld's files; GIMP rewrites menurc and
# tags.xml on close); Audacity's and Shotcut's are the ones provision_user.sh seeded (a clean close rewrites them,
# a killed Audacity leaves an unsaved project that the next start offers to recover)
OSWORLD_APP_CFG = [".config/GIMP", ".config/vlc", ".local/share/vlc", ".local/share/recently-used.xbel",
                   ".config/audacity", ".config/Meltytech"]
APP_CFG_TGZ = "/tmp/cuw/osworld_app_cfg.tgz"


def save_app_cfg(c: VMClient) -> None:
    c.sh_ok("mkdir -p /tmp/cuw && cd /home/user && tar czf %s --ignore-failed-read %s 2>/dev/null; test -s %s"
            % (APP_CFG_TGZ, " ".join(OSWORLD_APP_CFG), APP_CFG_TGZ))


def restore_app_cfg(c: VMClient, local_tgz: str = "") -> str:
    """Put the saved OSWorld app config back (from the VM's own snapshot, or a tarball from the host)."""
    if local_tgz:
        c.upload(local_tgz, APP_CFG_TGZ)
    c.sh_ok("cd /home/user && rm -rf %s && tar xzf %s && sha256sum %s | cut -c1-16"
            % (" ".join(OSWORLD_APP_CFG), APP_CFG_TGZ, APP_CFG_TGZ))
    return c.sh_ok("cd /home/user && find %s -type f | sort | xargs sha256sum | sha256sum | cut -c1-16"
                   % " ".join(p for p in OSWORLD_APP_CFG))


def cmd_restore_appcfg(c: VMClient, a) -> dict:
    digest = restore_app_cfg(c, a.from_tgz)
    print("restore-appcfg: OSWorld app config restored (tree digest %s)" % digest.strip())
    return {"digest": digest.strip()}


def wm_list(c: VMClient) -> list[str]:
    return (c.sh("wmctrl -lx").get("output") or "").splitlines()


def cmd_firstrun(c: VMClient, a) -> dict:
    shots = OUT_ROOT / "firstrun"
    shots.mkdir(parents=True, exist_ok=True)
    apps = a.apps.split(",") if a.apps else list(FIRSTRUN)
    res = {"at": now(), "apps": {}}
    c.upload(str(APP_PING), "/tmp/cuw/app_ping.py")
    save_app_cfg(c)
    for app in apps:
        spec = FIRSTRUN[app]
        before = set(wm_list(c))
        c.launch(spec["argv"])
        t0, found = time.time(), []
        while time.time() - t0 < a.wait:
            time.sleep(2)
            found = [ln for ln in wm_list(c) if ln not in before and spec["wm_class"] in ln.lower()]
            if found:
                break
        time.sleep(a.settle)
        rec = {"window_s": round(time.time() - t0, 1) if found else None, "windows": found,
               "all_windows": [ln for ln in wm_list(c) if ln not in before]}
        if spec["ping"]:
            d = c.execute(["timeout", "60", "/usr/bin/python3", "/tmp/cuw/app_ping.py", spec["ping"]], timeout=80)
            ping = parse_json_line(d.get("output")) or {"ok": False, "error": d.get("error")}
            rec["live_ok"], rec["live"] = bool(ping.get("ok")), ping
        png = shots / ("%s.png" % app)
        png.write_bytes(c.screenshot())
        rec["screenshot"] = str(png)
        # close: the app's own windows by WM_CLASS, then the process if it is still there ([x] in the pattern: pkill
        # never matches the shell that runs it)
        c.sh("for w in $(wmctrl -lx | awk 'tolower($3) ~ /%s/ {print $1}'); do wmctrl -ic $w; done" % spec["wm_class"])
        time.sleep(3)
        c.sh("pkill -f %s || true" % shlex.quote(spec["proc"]))
        time.sleep(1)
        rec["left_windows"] = [ln for ln in wm_list(c) if ln not in before]
        res["apps"][app] = rec
        print("firstrun %s: window %s, live %s" % (app, rec["window_s"], rec.get("live_ok")))
    res["osworld_app_cfg_digest"] = restore_app_cfg(c).strip()
    save("firstrun.json", res)
    return res


def cmd_layouts(c: VMClient, a) -> dict:
    """Shotcut's layout with the Notes panel shown: start Shotcut on the seeded settings, maximize it, View > Notes
 (shotcut_layout.py, over AT-SPI), close it so it saves its window state, keep that settings file as the spec's
 layouts.notes, and put the seeded settings back. The setup executor copies it in for a project with notes."""
    spec = load_spec()
    dest = ((spec.get("shotcut") or {}).get("layouts") or {}).get("notes")
    if not dest:
        print("layouts: the spec names no Shotcut layout")
        return {}
    c.upload(str(HERE / "shotcut_layout.py"), "/tmp/cuw/shotcut_layout.py")
    conf = "/home/user/.config/Meltytech/Shotcut.conf"
    c.sh_ok("cp %s /tmp/cuw/Shotcut.conf.seeded" % conf)
    before = set(wm_list(c))
    c.launch(FIRSTRUN["shotcut"]["argv"])
    win, t0 = None, time.time()
    while time.time() - t0 < a.wait and win is None:
        time.sleep(2)
        win = next((ln.split()[0] for ln in wm_list(c) if ln not in before and "shotcut.shotcut" in ln.lower()
                    and ln.rstrip().endswith("Shotcut")), None)
    if win is None:
        raise SystemExit("layouts: no Shotcut window within %ss" % a.wait)
    time.sleep(a.settle)
    c.sh("wmctrl -i -r %s -b add,maximized_vert,maximized_horz" % win)
    time.sleep(2)
    d = c.execute(["timeout", "60", "/usr/bin/python3", "/tmp/cuw/shotcut_layout.py", "Notes"], timeout=80)
    shown = parse_json_line(d.get("output")) or {"ok": False, "error": d.get("error")}
    png = OUT_ROOT / "firstrun" / "shotcut_notes_layout.png"
    png.parent.mkdir(parents=True, exist_ok=True)
    png.write_bytes(c.screenshot())
    # a clean close (the window's close button): Shotcut writes geometry2 and windowState2 as it quits
    c.sh("wmctrl -ic %s" % win)
    for _ in range(20):
        time.sleep(1)
        if not (c.sh("pgrep -f %s" % shlex.quote(FIRSTRUN["shotcut"]["proc"])).get("output") or "").strip():
            break
    saved = c.sh_ok("grep -c '^windowState2=' %s || true" % conf).strip()
    res = {"panel": shown, "screenshot": str(png), "window_state_saved": saved == "1"}
    if not shown.get("ok") or saved != "1":
        c.sh("cp /tmp/cuw/Shotcut.conf.seeded %s" % conf)
        save("layouts.json", res)
        raise SystemExit("layouts: the Notes layout was not saved: %s" % json.dumps(res))
    c.sudo("install -D -m 0644 %s %s" % (conf, shlex.quote(dest)))
    c.sh_ok("cp /tmp/cuw/Shotcut.conf.seeded %s && rm -rf /home/user/.local/share/Meltytech" % conf)
    res["layout"] = dest
    res["layout_sha256"] = c.sha256(dest)
    save("layouts.json", res)
    print("layouts: %s saved (Notes panel at %s)" % (dest, shown.get("extents")))
    return res


def run_facts(c: VMClient) -> dict:
    c.upload(str(HERE / "vm_facts.py"), "/tmp/cuw/vm_facts.py")
    d = c.execute(["timeout", "110", "/usr/bin/python3", "/tmp/cuw/vm_facts.py"], timeout=130)
    f = parse_json_line(d.get("output"))
    if not f:
        raise SystemExit("facts: no JSON from vm_facts.py: %s" % (d.get("error") or d.get("output"))[-500:])
    return f


def cmd_facts(c: VMClient, a) -> dict:
    f = run_facts(c)
    p = save(a.out or "facts.json", f)
    print("facts: %s" % p)
    return f


def docker(*args: str, check: bool = True) -> str:
    env = dict(os.environ, DOCKER_HOST=DOCKER_HOST)
    p = subprocess.run(["docker", *args], capture_output=True, text=True, env=env)
    if check and p.returncode != 0:
        raise SystemExit("docker %s: %s" % (" ".join(args), p.stderr.strip()))
    return p.stdout.strip()


def cmd_finalize(c: VMClient, a) -> dict:
    spec = load_spec()
    vm_dir = Path(os.environ.get("CUW_VM_DIR", "var/vm"))
    disk = vm_dir / spec["disk"]
    name = slot_ports(a.slot)["container"]
    labels = json.loads(docker("inspect", "-f", "{{json .Config.Labels}}", name))
    if labels.get("cuw.mode") != "provision" or labels.get("cuw.disk") != spec["disk"]:
        raise SystemExit("finalize: %s is not provisioning %s (labels %s)" % (name, spec["disk"], labels))
    # what firstrun's app starts leave behind: Audacity's unsaved project and pipes, Shotcut's recent list and log,
    # HandBrake's activity logs and pid files
    c.sh("rm -rf /var/tmp/audacity-user/* /tmp/audacity_script_pipe.* /home/user/.local/share/Meltytech "
         "/home/user/.config/ghb/Activity.log.* /home/user/.config/ghb/ghb.pid.*")
    facts = run_facts(c)
    manifest = {"version": spec["version"], "disk": spec["disk"], "base": spec["base"], "built_at": now(),
                "spec": render_spec(spec), "apps": facts.get("apps"), "dpkg": facts.get("dpkg"),
                "python3": facts.get("python3"), "os": facts.get("os"), "venv": facts.get("venv"),
                "session": facts.get("session")}
    c.upload_bytes(json.dumps(manifest, indent=1, sort_keys=True).encode(), "/tmp/cuw/manifest.json")
    c.upload_bytes((spec["disk"] + "\n").encode(), "/tmp/cuw/cuw-image")
    c.sudo("install -D -m 0644 /tmp/cuw/manifest.json /etc/cuw/manifest.json && "
           "install -m 0644 /tmp/cuw/cuw-image %s && rm -rf /tmp/cuw/provision /tmp/cuw_* && sync" % IMAGE_MARKER)
    # a clean guest power-off flushes the guest's page cache into the disk; qemu then exits and the container stops
    try:
        c.sudo("sync; (sleep 1; systemctl poweroff) >/dev/null 2>&1 &", timeout=10)
    except Exception:  # noqa: BLE001 - the server goes away during power-off
        pass
    t0 = time.time()
    while time.time() - t0 < a.poweroff_wait:
        state = docker("inspect", "-f", "{{.State.Status}}", name, check=False)
        if state != "running":
            break
        time.sleep(2)
    state = docker("inspect", "-f", "{{.State.Status}}", name, check=False)
    if state == "running":
        raise SystemExit("finalize: the guest did not power off within %ss; disk NOT frozen" % a.poweroff_wait)
    docker("rm", "-f", name)
    os.chmod(disk, 0o444)
    (vm_dir / (spec["disk"] + ".frozen")).write_text(now() + "\n", encoding="utf-8")
    host_manifest = dict(manifest, disk_sha256=sha256_file(disk), disk_bytes=disk.stat().st_size,
                         base_sha256=(vm_dir / "base_Ubuntu.qcow2.sha256").read_text().split()[0]
                         if (vm_dir / "base_Ubuntu.qcow2.sha256").exists() else None,
                         poweroff_s=round(time.time() - t0, 1))
    (vm_dir / (spec["disk"] + ".manifest.json")).write_text(json.dumps(host_manifest, indent=1, sort_keys=True),
                                                            encoding="utf-8")
    if a.keep_current:
        print("finalize: CURRENT left at %s (--keep-current); move it after the smoke test and the tests pass"
              % (vm_dir / "CURRENT").read_text().strip())
    else:
        (vm_dir / "CURRENT").write_text(spec["disk"] + "\n", encoding="utf-8")
    save("finalize.json", {k: host_manifest[k] for k in ("disk", "disk_sha256", "disk_bytes", "built_at",
                                                         "poweroff_s", "base_sha256")})
    print("finalize: %s frozen (%d bytes)%s" % (disk, host_manifest["disk_bytes"],
                                                "" if a.keep_current else ", CURRENT -> %s" % spec["disk"]))
    return host_manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("step", choices=["create", "render", "provision", "firstrun", "layouts", "facts", "finalize",
                                     "restore-appcfg", "all"])
    ap.add_argument("--from-tgz", default="", help="restore-appcfg: a host tarball of the OSWorld app config")
    ap.add_argument("--slot", type=int, default=21)
    ap.add_argument("--apps", default="", help="firstrun: comma-separated subset of %s" % ",".join(FIRSTRUN))
    ap.add_argument("--wait", type=float, default=60.0, help="firstrun: seconds to wait for each window")
    ap.add_argument("--settle", type=float, default=6.0, help="firstrun: seconds after the window appears")
    ap.add_argument("--out", default="", help="facts: output file name under %s" % OUT_ROOT)
    ap.add_argument("--poweroff-wait", type=float, default=180.0)
    ap.add_argument("--keep-current", action="store_true",
                    help="finalize: freeze the disk but leave CURRENT as it is (move it once the new disk passed)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    c = VMClient(slot_url(a.slot))
    if a.step == "create":
        cmd_create(c, a)
        return 0
    if a.step != "render" and not c.alive():
        raise SystemExit("no VM server at %s; run scripts/vm_up.sh %d --provision first" % (c.base_url, a.slot))
    steps = ["render", "provision", "firstrun", "layouts", "facts", "finalize"] if a.step == "all" else [a.step]
    for s in steps:
        globals()["cmd_" + s.replace("-", "_")](c, a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
