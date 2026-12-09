#!/usr/bin/env python3
# smoke test of a ComputerUseWorld VM: boot, image checks, app_ops core ping, each app's window and live-control ping.
"""vm_smoke: is this VM ready for ComputerUseWorld?

Plain words: switch the VM on, check it is our image, knock on the app_ops door, then open every app one at a time,
check its window appears and its control channel answers, and close it again. One line per check; the full report is
saved as JSON.

Usage (tau2av python):
 $PY scripts/vm_smoke.py --slot 21 [--boot] [--down] [--disk NAME] [--apps calc,chrome,...] [--owner b09] [--skip-banner]
 --boot start the slot first from the current disk (scripts/vm_up.sh SLOT --fresh)
 --disk the disk to boot and expect instead of CURRENT (a new disk is smoke tested before CURRENT moves to it)
 --down remove the slot's VM at the end (scripts/vm_down.sh)
Exit 0 when every check passed.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

WORLD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORLD / "src" / "vm" / "setup"))
from executor import (Executor, app_ops_package_files, launch_command, load_window_specs, tar_dirs,  # noqa: E402
                      window_matches)
from vmclient import VMClient, parse_json_line, slot_ports  # noqa: E402

OUT = Path(os.environ.get("CUW_B09_OUT", "var/cuw/b09")) / "smoke"
VM_DIR = Path(os.environ.get("CUW_VM_DIR", "var/vm"))
APP_OPS_ROOT = "/home/user/.cuw"

# per app: the live-control channel app_ping.py checks (None: the window is the check) and an extra CLI check
APP_CHECKS = {
    "calc": {"channel": "uno"}, "writer": {"channel": "uno"}, "impress": {"channel": "uno"},
    "chrome": {"channel": "cdp"}, "thunderbird": {"channel": None}, "vscode": {"channel": None},
    "os": {"channel": None},
    "shotcut": {"channel": None, "cli": "/opt/shotcut/Shotcut.app/melt --version 2>&1 | head -1"},   # the bundle's melt
    "audacity": {"channel": "audacity"}, "gimp": {"channel": "scriptfu"}, "vlc": {"channel": "vlc"},
    "handbrake": {"channel": None, "cli": "HandBrakeCLI --version 2>/dev/null | head -1"},
}
# where the image ships a launcher that also opens the control channel, the smoke test uses it (docs/VM.md)
LIVE_LAUNCH = {"gimp": "/usr/local/bin/cuw-gimp"}

# the venv's imports, its matplotlib backend and torch's device, run by the venv's own python (argv: imports)
VENV_CODE = """
import importlib, json, os, sys
v = {m: getattr(importlib.import_module(m), "__version__", "yes") for m in sys.argv[1:]}
import matplotlib, torch
x = torch.nn.Linear(4, 2)(torch.ones(3, 4)).sum().item()
print(json.dumps({"python": sys.version.split()[0], "prefix": sys.prefix, "versions": v,
                  "backend": matplotlib.get_backend(), "cuda": torch.cuda.is_available(), "torch_ok": x == x}))
"""
# a 440 Hz tone played to the default sink while its monitor source is recorded; the recording's RMS says whether
# desktop audio reaches the monitor (what a desktop-audio stream records). System python, stdlib only.
AUDIO_CODE = """
import json, math, os, struct, subprocess, tempfile, time, wave
env = dict(os.environ, XDG_RUNTIME_DIR="/run/user/%d" % os.getuid())
def sh(cmd):
    return subprocess.run(cmd, shell=True, env=env, capture_output=True, text=True, timeout=20)
info = dict(l.split(": ", 1) for l in sh("pactl info").stdout.splitlines() if ": " in l)
sink = info.get("Default Sink")
sources = [l.split("\\t")[1] for l in sh("pactl list short sources").stdout.splitlines() if "\\t" in l]
d = tempfile.mkdtemp(prefix="cuw_audio_")
tone = os.path.join(d, "tone.wav")
with wave.open(tone, "wb") as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(44100)
    w.writeframes(b"".join(struct.pack("<hh", s, s) for s in
                           (int(12000 * math.sin(2 * math.pi * 440 * i / 44100)) for i in range(44100 * 3))))
rec = subprocess.Popen(["parec", "-d", "%s.monitor" % sink, "--format=s16le", "--rate=44100", "--channels=2",
                        os.path.join(d, "rec.raw")], env=env)
time.sleep(0.3)
play = subprocess.run(["paplay", tone], env=env, capture_output=True, text=True, timeout=20)
time.sleep(0.3)
rec.terminate(); rec.wait(5)
raw = open(os.path.join(d, "rec.raw"), "rb").read() if os.path.exists(os.path.join(d, "rec.raw")) else b""
n = len(raw) // 2
rms = math.sqrt(sum(s * s for s in struct.unpack("<%dh" % n, raw[:2 * n])) / n) if n else 0.0
subprocess.run(["rm", "-rf", d])
print(json.dumps({"server": info.get("Server Name"), "version": info.get("Server Version"), "default_sink": sink,
                  "default_source": info.get("Default Source"), "sources": sources, "play_rc": play.returncode,
                  "recorded_s": round(n / 2 / 44100, 2), "rms": round(rms, 1)}))
"""


def ini_has(text: str, section: str, key: str, value: str) -> bool:
    """True when `key=value` stands under `[section]` in an INI-style text (Audacity's audacity.cfg)."""
    cur = None
    for ln in text.splitlines():
        ln = ln.strip()
        if ln.startswith("[") and ln.endswith("]"):
            cur = ln[1:-1]
        elif cur == section and ln.split("=", 1)[0] == key:
            return ln.split("=", 1)[1] == value if "=" in ln else False
    return False


def clock_skew(c: VMClient, tries: int = 3):
    """The VM's clock minus the host's, in seconds (B12: sent-mail times are the VM's clock against the host's t0).
 The host time is taken halfway through the request; the try with the shortest round trip wins. None when the VM
 gives no number. A scenario with `start.clock` moves the VM's clock on purpose: check before the setup executor."""
    best = None
    for _ in range(tries):
        t0 = time.time()
        out = (c.sh("date +%s.%N").get("output") or "").strip()
        t1 = time.time()
        try:
            vm = float(out.split()[-1])
        except (ValueError, IndexError):
            continue
        rtt = t1 - t0
        if best is None or rtt < best[0]:
            best = (rtt, vm - (t0 + t1) / 2)
    return None if best is None else round(best[1], 3)


def chrome_pref(prefs: dict, dotted: str):
    """A Chrome preference by its dotted path (None when it is not set)."""
    node = prefs
    for k in dotted.split("."):
        if not isinstance(node, dict) or k not in node:
            return None
        node = node[k]
    return node


class Smoke:
    def __init__(self, slot: int, verbose: bool = True, disk: str = ""):
        self.slot = slot
        self.disk = disk   # the disk this VM should be; empty: the one CURRENT names
        self.ports = slot_ports(slot)
        self.c = VMClient("http://127.0.0.1:%d" % self.ports["server"])
        self.checks: list[dict] = []
        self.verbose = verbose

    def check(self, name: str, ok: bool, **detail) -> bool:
        self.checks.append(dict(name=name, ok=bool(ok), **detail))
        if self.verbose:
            short = json.dumps(detail, default=str)
            print("%-28s %s  %s" % (name, "ok  " if ok else "FAIL", short[:220]), flush=True)
        return ok

    # ------------------------------------------------------------------ image
    def image(self, skip_banner: bool) -> None:
        c = self.c
        self.check("server", c.alive())
        ss = c.post_json("/screen_size", {}).json()
        self.check("screen_1920x1080", ss.get("width") == 1920 and ss.get("height") == 1080, screen=ss)
        man = c.sh("cat /etc/cuw/manifest.json 2>/dev/null").get("output") or ""
        try:
            m = json.loads(man)
        except ValueError:
            m = {}
        want = self.disk or ((VM_DIR / "CURRENT").read_text().strip() if (VM_DIR / "CURRENT").exists() else None)
        self.check("image_manifest", bool(m) and (want is None or m.get("disk") == want),
                   version=m.get("version"), disk=m.get("disk"), current=want)
        self.image_settings(m.get("spec") or {})
        out = c.sh("systemctl is-active cuw-sites osworld; getent hosts supplier.test crm.test intranet.test "
                   "travel.test | awk '{print $1}' | sort -u; curl -s -m 5 -o /dev/null -w '%{http_code}' "
                   "-H 'Host: supplier.test' http://127.0.0.1/").get("output") or ""
        lines = out.split()
        self.check("site_router", lines[:2] == ["active", "active"] and "127.0.0.1" in lines and
                   lines[-1] in ("502", "200", "302"), detail=lines)
        skew = clock_skew(c)
        self.check("clock_skew", skew is not None and abs(skew) <= 1.0, skew_s=skew)
        if not skip_banner:
            up = float((c.sh("cut -d' ' -f1 /proc/uptime").get("output") or "0").strip() or 0)
            if up < 90:
                time.sleep(90 - up)  # update-notifier starts 60 s after login; give it its chance to show
            from PIL import Image
            import numpy as np
            img = Image.open(io.BytesIO(c.screenshot())).convert("L")
            a = np.asarray(img, dtype=np.int32)[:, 810:1110]
            light = (a > 235).mean(axis=1)
            banner = all(light[y] > 0.97 for y in range(34, 49))
            self.check("no_standing_banner", not banner, uptime_s=round(max(up, 90)))

    def image_settings(self, spec: dict) -> None:
        """What the disk's own manifest says its spec put in: apt packages, Chrome wrappers, VS Code keys, saved
 layouts (each part checked only when that disk's spec has it, so an older disk is judged by its own spec)."""
        c = self.c
        pkgs = [p for g in ((spec.get("apt") or {}).get("install") or {}).values() for p in g]
        if pkgs:
            out = c.sh("dpkg-query -W -f '${Package} ${Status}\\n' %s 2>&1" % " ".join(pkgs)).get("output") or ""
            missing = [p for p in pkgs if "%s install ok installed" % p not in out]
            self.check("apt_packages", not missing, n=len(pkgs), missing=missing)
        purge = (spec.get("apt") or {}).get("purge") or []
        if purge:
            out = c.sh("dpkg-query -W -f '${Package} ${Status}\\n' %s 2>/dev/null" % " ".join(purge)).get("output") or ""
            left = [p for p in purge if "%s install ok installed" % p in out]
            self.check("apt_purged", not left, n=len(purge), still_installed=left)
        aud = (spec.get("audacity") or {}).get("settings") or {}
        if aud:
            text = c.sh("cat /home/user/.config/audacity/audacity.cfg 2>/dev/null").get("output") or ""
            diff = [k for k, v in aud.items() if not ini_has(text, k.split("/", 1)[0], k.split("/", 1)[1], str(v))]
            self.check("audacity_settings", not diff, differ=diff)
        hb = (spec.get("handbrake") or {}).get("preferences") or {}
        if hb:
            raw = c.sh("cat /home/user/.config/ghb/preferences.json 2>/dev/null").get("output") or "{}"
            try:
                have = (json.loads(raw).get("Preferences") or {})
            except (ValueError, AttributeError):
                have = {}
            diff = {k: have.get(k) for k, v in hb.items() if have.get(k) != v}
            self.check("handbrake_prefs", not diff, differ=diff)
        chrome = spec.get("chrome") or {}
        if chrome.get("wrappers"):
            bad = []
            for name in chrome["wrappers"]:
                text = c.sh("cat /usr/local/bin/%s 2>/dev/null; command -v %s" % (name, name)).get("output") or ""
                lines = text.strip().splitlines()
                first_on_path = bool(lines) and lines[-1].strip() == "/usr/local/bin/%s" % name
                has_flags = all(f.split("=", 1)[0] in text for f in chrome.get("flags") or [])
                if not (first_on_path and has_flags):
                    bad.append(name)
            self.check("chrome_wrappers", not bad, wrappers=chrome["wrappers"], bad=bad)
        if chrome.get("prefs") or chrome.get("clear_downloads"):
            code = ("import json, os, sqlite3; p = os.path.expanduser('~/.config/google-chrome/Default'); "
                    "d = json.load(open(p + '/Preferences')); "
                    "con = sqlite3.connect('file:%s/History?mode=ro' % p, uri=True); "
                    "print(json.dumps({'prefs': d, 'downloads': con.execute('select count(*) from downloads')"
                    ".fetchone()[0]}))")
            got = parse_json_line(c.execute(["/usr/bin/python3", "-c", code], timeout=30).get("output")) or {}
            diff = {k: chrome_pref(got.get("prefs") or {}, k) for k, v in (chrome.get("prefs") or {}).items()
                    if chrome_pref(got.get("prefs") or {}, k) != v}
            n = got.get("downloads")
            self.check("chrome_profile", bool(got) and not diff and (not chrome.get("clear_downloads") or n == 0),
                       differ=diff, downloads=n)
        gimprc = (spec.get("gimp") or {}).get("gimprc") or {}
        if gimprc:
            text = c.sh("cat /home/user/.config/GIMP/2.10/gimprc 2>/dev/null").get("output") or ""
            missing = [k for k, v in gimprc.items() if "(%s %s)" % (k, v) not in text]
            self.check("gimprc", not missing, missing=missing)
        marker = c.sh("cat /etc/cuw-image 2>/dev/null").get("output") or ""
        n_ver = str(spec.get("version") or "").rsplit("-", 1)[-1]
        if spec.get("disk") and n_ver.isdigit() and int(n_ver) >= 6:   # the marker exists from the image
            self.check("image_marker", marker.strip() == spec["disk"], marker=marker.strip())
        vs = (spec.get("vscode") or {}).get("settings") or {}
        if vs:
            raw = c.sh("cat /home/user/.config/Code/User/settings.json").get("output") or "{}"
            try:
                have = json.loads(raw)
            except ValueError:
                have = {}
            diff = {k: have.get(k) for k, v in vs.items() if have.get(k) != v}
            self.check("vscode_settings", not diff, differ=diff)
        layouts = (spec.get("shotcut") or {}).get("layouts") or {}
        if layouts:
            out = c.sh("for f in %s; do grep -q '^windowState2=' \"$f\" && echo \"$f\"; done"
                       % " ".join(layouts.values())).get("output") or ""
            missing = [v for v in layouts.values() if v not in out.split()]
            self.check("shotcut_layouts", not missing, layouts=sorted(layouts), missing=missing)
        self.image_v7(spec)

    def image_v7(self, spec: dict) -> None:
        """the local debs, python3 -m venv, the project venv, the system python untouched, the git identity, the
 systemd user instance and the sound server's monitor source (each only when the disk's spec has it)."""
        c = self.c
        debs = (spec.get("local_debs") or {}).get("files") or {}
        if debs:
            want = {f.split("_")[0]: f.split("_")[1].replace("%7e", "~") for f in debs}
            out = c.sh("dpkg-query -W -f '${Package} ${Version}\\n' %s 2>&1" % " ".join(want)).get("output") or ""
            have = dict(ln.split(" ", 1) for ln in out.splitlines() if " " in ln)
            diff = {k: have.get(k) for k, v in want.items() if have.get(k) != v}
            self.check("local_debs", not diff, differ=diff)
            d = c.sh("d=$(mktemp -d) && /usr/bin/python3 -m venv $d/v && $d/v/bin/python -m pip --version; "
                     "rc=$?; rm -rf $d; exit $rc", timeout=90)
            self.check("python3_venv", d.get("returncode") == 0, pip=(d.get("output") or "").strip()[:80])
        venv = spec.get("venv") or {}
        if venv:
            py = venv["path"] + "/bin/python"
            d = c.execute(["env", "MPLCONFIGDIR=/tmp/cuw_smoke_mpl", py, "-c", VENV_CODE] + list(venv["imports"]),
                          timeout=120)
            got = parse_json_line(d.get("output")) or {}
            owner = (c.sh("stat -c %%U %s" % venv["path"]).get("output") or "").strip()
            ok = (bool(got) and got.get("prefix") == venv["path"] and set(got.get("versions") or {}) ==
                  set(venv["imports"]) and got.get("backend", "").lower() == str(venv.get("matplotlib_backend",
                  got.get("backend"))).lower() and got.get("cuda") is False and got.get("torch_ok") and
                  owner == venv.get("owner", owner))
            self.check("venv", ok, owner=owner, **(got or {"error": (d.get("error") or d.get("output") or "")[-300:]}))
            # the system python is OSWorld's: `python` in a terminal is /usr/bin/python, its numpy is 1.26.2, it has
            # no pandas or torch (the venv's packages never leak into it)
            out = c.sh("bash -ic 'command -v python; command -v pip; python --version' 2>/dev/null; /usr/bin/python3 "
                       "-c 'import numpy; print(numpy.__version__)'; /usr/bin/python3 -c 'import pandas' 2>&1 | "
                       "tail -1").get("output") or ""
            lines = out.strip().splitlines()
            ok = (len(lines) >= 5 and lines[0] == "/usr/bin/python" and lines[1] == "/usr/bin/pip"
                  and lines[2] == "Python 3.10.12" and lines[3] == "1.26.2" and "No module named" in lines[4])
            self.check("system_python", ok, lines=lines)
        git = spec.get("git") or {}
        if git:
            have = {k: (c.sh("git config --global %s" % k).get("output") or "").strip() for k in git}
            self.check("git_identity", have == {k: str(v) for k, v in git.items()}, have=have)
        if "user_session" in spec:
            d = c.sh("systemctl --user is-system-running; systemctl --user status >/dev/null; echo rc=$?; "
                     "loginctl show-user user -p Linger --value")
            lines = (d.get("output") or "").split()
            linger = "yes" if (spec.get("user_session") or {}).get("linger") else "no"
            self.check("systemd_user", lines == ["running", "rc=0", linger], detail=lines)
        audio = spec.get("audio") or {}
        if audio:
            d = c.execute(["timeout", "60", "/usr/bin/python3", "-c", AUDIO_CODE], timeout=80)
            got = parse_json_line(d.get("output")) or {}
            ok = (got.get("server") == audio.get("server") and got.get("default_sink") == audio.get("default_sink")
                  and audio.get("monitor_source") in (got.get("sources") or []) and got.get("play_rc") == 0
                  and got.get("rms", 0) > 1000)
            self.check("audio_monitor", ok, **(got or {"error": (d.get("error") or d.get("output") or "")[-300:]}))

    # ------------------------------------------------------------------ app_ops core
    def core(self) -> None:
        pkg = WORLD / "src" / "vm" / "app_ops"
        if not (pkg / "core.py").exists():
            self.check("app_ops_core", False, error="src/vm/app_ops/core.py not there")
            return
        # the same files the setup executor and the harness upload (top-level *.py, none named test*)
        files = [(p, "cuw_app_ops/" + n) for n, p, _ in app_ops_package_files(WORLD)]
        self.c.upload_bytes(tar_dirs([], files=files), "/tmp/cuw/cuw_app_ops.tgz")
        self.c.sh_ok("mkdir -p %s && rm -rf %s/cuw_app_ops && tar xzf /tmp/cuw/cuw_app_ops.tgz -C %s"
                     % (APP_OPS_ROOT, APP_OPS_ROOT, APP_OPS_ROOT))
        code = ("import sys, json; sys.path.insert(0, %r); from cuw_app_ops import core; "
                "print(core.run(json.dumps({'op': 'core.ping', 'args': {}, 'lock_wait_s': 5})))" % APP_OPS_ROOT)
        d = self.c.run_python(code)
        r = parse_json_line(d.get("output")) or {}
        rec = (r.get("receipt") or {})
        detail = r.get("detail") or {}
        info = {k: (detail.get(k) if k in detail else rec.get(k))
                for k in ("version", "ops", "apps", "load_errors", "missing_required")}
        # every module loads and every app registers its required ops (locate, snapshot)
        whole = not info.get("load_errors") and not info.get("missing_required")
        self.check("app_ops_core", bool(r.get("ok")) and whole, **info, error=r.get("error") or d.get("error"))

    # ------------------------------------------------------------------ apps
    def apps(self, which: list[str]) -> None:
        specs = load_window_specs(WORLD)
        ex = Executor(self.c, slot=self.slot, park_pointer=False, log=lambda m: None)
        ex.report = {"steps": {}}
        ex.wait_desktop()
        shots = OUT / ("slot%d_apps" % self.slot)
        shots.mkdir(parents=True, exist_ok=True)
        for app in which:
            spec = specs[app][0]
            cmd = launch_command(spec, None)
            if app in LIVE_LAUNCH:
                cmd = cmd.replace(cmd.split()[0], LIVE_LAUNCH[app], 1)
            t0 = time.time()
            try:
                opened = ex.open_windows([{"app": app, "window": spec.name, "command": cmd, "maximize": True}])[0]
            except Exception as e:  # noqa: BLE001 - one app failing never stops the others
                self.check("app_%s" % app, False, command=cmd, error=str(e)[:300])
                self.close(spec)
                continue
            rec = {"command": cmd, "window_s": opened["s"], "wm_class": opened["wm_class"], "title": opened["title"]}
            ok = True
            ch = APP_CHECKS[app]["channel"]
            if ch:
                ping, t1 = {}, time.time()
                while time.time() - t1 < 60:
                    # app_ping waits for the app to finish starting (Audacity: up to 40 s) before it knocks
                    d = self.c.execute(["timeout", "55", "/usr/bin/python3", "/tmp/cuw/app_ping.py", ch], timeout=70)
                    ping = parse_json_line(d.get("output")) or {"ok": False, "error": d.get("error")}
                    if ping.get("ok"):
                        break
                    time.sleep(2)
                rec["ping"] = ping
                ok = ok and bool(ping.get("ok"))
                if app == "chrome":  # OSWorld's getters reach Chrome from the host through the socat bridge
                    import requests
                    try:
                        v = requests.get("http://127.0.0.1:%d/json/version" % self.ports["chrome_devtools"],
                                         timeout=5).json()
                        rec["host_cdp"] = v.get("Browser")
                    except Exception as e:  # noqa: BLE001
                        rec["host_cdp"] = "error: %s" % e
                        ok = False
            cli = APP_CHECKS[app].get("cli")
            if cli:
                rec["cli"] = (self.c.sh(cli).get("output") or "").strip()
                ok = ok and bool(rec["cli"])
            (shots / ("%s.png" % app)).write_bytes(self.c.screenshot())
            rec["s"] = round(time.time() - t0, 1)
            self.check("app_%s" % app, ok, **rec)
            self.close(spec)

    def close(self, spec) -> None:
        wins = [w for w in parse_wins(self.c) if window_matches(w, spec)]
        for w in wins:
            self.c.sh("wmctrl -ic %s" % w.id)
        time.sleep(2)
        left = [w for w in parse_wins(self.c) if window_matches(w, spec)]
        if left:  # a save prompt or a slow exit: close by force (smoke VMs are thrown away)
            self.c.sh("for w in %s; do xdotool windowkill $((w)) 2>/dev/null; done; true"
                      % " ".join(w.id for w in left))
            time.sleep(1)


def parse_wins(c: VMClient):
    from executor import parse_wmctrl_lx
    return parse_wmctrl_lx(c.sh("wmctrl -lx").get("output") or "")


def sh(cmd: list[str]) -> int:
    print("+ " + " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=str(WORLD))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--slot", type=int, required=True)
    ap.add_argument("--boot", action="store_true")
    ap.add_argument("--down", action="store_true")
    ap.add_argument("--owner", default=os.environ.get("CUW_AGENT", "b09"))
    ap.add_argument("--apps", default=",".join(APP_CHECKS))
    ap.add_argument("--skip-banner", action="store_true")
    ap.add_argument("--disk", default="", help="boot (with --boot) and expect this disk instead of CURRENT's")
    a = ap.parse_args(argv)
    if a.boot and sh(["scripts/vm_up.sh", str(a.slot), "--fresh", "--owner", a.owner]
                     + (["--disk", a.disk] if a.disk else [])) != 0:
        return 4
    s = Smoke(a.slot, disk=a.disk)
    t0 = time.time()
    try:
        s.c.upload(str(WORLD / "src" / "vm" / "setup" / "app_ping.py"), "/tmp/cuw/app_ping.py")
        s.image(a.skip_banner)
        s.core()
        s.apps([x for x in a.apps.split(",") if x])
    finally:
        OUT.mkdir(parents=True, exist_ok=True)
        rep = {"slot": a.slot, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "s": round(time.time() - t0, 1),
               "ok": all(c["ok"] for c in s.checks), "checks": s.checks}
        p = OUT / ("slot%d_%s.json" % (a.slot, time.strftime("%Y%m%d_%H%M%S")))
        p.write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
        print("vm_smoke: %d/%d checks ok in %.0fs; report %s" % (
            sum(c["ok"] for c in s.checks), len(s.checks), rep["s"], p))
        if a.down:
            sh(["scripts/vm_down.sh", str(a.slot), "--owner", a.owner])
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
