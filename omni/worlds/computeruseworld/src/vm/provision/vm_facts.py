# runs INSIDE a ComputerUseWorld VM (python3.10, stdlib only): records what the image has, as one JSON line.
"""What the VM image has: OS, python3 and its modules, each app's version and live-control settings, tools, services.

Plain words: a checklist the VM fills in about itself. the owner runs it before and after provisioning and writes the
answers into docs/VM.md; vm_smoke.py runs it to confirm a VM is the image it should be.

Run: /usr/bin/python3 vm_facts.py prints one JSON object on the last line
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys

HOME = os.path.expanduser("~")


def run(cmd, timeout=20):
    """(exit code, stdout+stderr stripped) of a shell command; never raises."""
    try:
        p = subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
                           env=dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":0")))
        return p.returncode, p.stdout.decode("utf-8", "replace").strip()
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except Exception as e:  # noqa: BLE001 - a fact we could not read is recorded, never fatal
        return None, "error: %s" % e


def first_line(cmd, timeout=20):
    rc, out = run(cmd, timeout)
    line = out.splitlines()[0].strip() if out else ""
    return line if rc == 0 else ("(exit %s) %s" % (rc, line[:160]))


def dpkg_versions(pkgs):
    rc, out = run("dpkg-query -W -f='${Package} ${Version} ${db:Status-Abbrev}\\n' %s 2>/dev/null" % " ".join(pkgs))
    have = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2][1:2] == "i":   # installed: "ii", or "hi" when held (apt-mark hold)
            have[parts[0]] = parts[1]
    return {p: have.get(p) for p in pkgs}


def py_modules(mods):
    """{module: version or "yes", or None when /usr/bin/python3 cannot import it}."""
    res = {}
    for m in mods:
        code = ("import importlib\ntry:\n m = importlib.import_module(%r)\n print(getattr(m, '__version__', '') or 'yes')\n"
                "except Exception as e:\n print('MISSING ' + type(e).__name__)" % m)
        try:
            p = subprocess.run(["/usr/bin/python3", "-c", code], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               timeout=20)
            out = p.stdout.decode("utf-8", "replace").strip().splitlines()
        except (subprocess.TimeoutExpired, OSError):
            out = ["MISSING timeout"]
        last = out[-1] if out else "MISSING no output"
        res[m] = None if last.startswith("MISSING") else str(last)
    return res


def file_has(path, pattern):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return bool(re.search(pattern, f.read(), re.M))
    except OSError:
        return None


def chrome_facts():
    desk = "/usr/share/applications/google-chrome.desktop"
    exec_line = None
    try:
        with open(desk, encoding="utf-8") as f:
            exec_line = next((ln.strip() for ln in f if ln.startswith("Exec=")), None)
    except OSError:
        pass
    pol = sorted(glob.glob("/etc/opt/chrome/policies/managed/*.json"))
    return {"version": first_line("google-chrome --version"), "desktop_exec": exec_line,
            "managed_policies": pol, "first_run_marker": os.path.exists(HOME + "/.config/google-chrome/First Run"),
            "profile": os.path.isdir(HOME + "/.config/google-chrome/Default"),
            "devtools_listening": run("ss -ltnH | grep -E ':(1337|9222) ' ")[1] or None}


def gimp_facts():
    sf = sorted(glob.glob("/usr/lib/gimp/2.0/plug-ins/script-fu/script-fu")) or sorted(
        glob.glob("/usr/lib/x86_64-linux-gnu/gimp/2.0/plug-ins/script-fu/script-fu"))
    pyfu = sorted(glob.glob("/usr/lib/gimp/2.0/plug-ins/python-eval/*")) + sorted(
        glob.glob("/usr/lib/x86_64-linux-gnu/gimp/2.0/plug-ins/python-eval/*"))
    return {"version": first_line("gimp --version"), "script_fu_plugin": sf, "python_fu": bool(pyfu),
            "gimprc_dir": sorted(glob.glob(HOME + "/.config/GIMP/*")),
            "script_fu_server_listening": run("ss -ltnH | grep -E ':10008 '")[1] or None}


def vlc_facts():
    rc = HOME + "/.config/vlc/vlcrc"
    return {"version": first_line("vlc --version 2>/dev/null | head -1"),
            "vlcrc": os.path.exists(rc), "http_extraintf": file_has(rc, r"^extraintf=.*http"),
            "http_password_set": file_has(rc, r"^http-password=\S+"),
            "http_lua_module": bool(glob.glob("/usr/lib/x86_64-linux-gnu/vlc/lua/http/*") + glob.glob("/usr/share/vlc/lua/http/*")),
            "listening_8080": run("ss -ltnH | grep -E ':8080 '")[1] or None}


def audacity_facts():
    """Audacity 3.7.8 from its bundle (/opt/audacity) or the apt 2.4.2."""
    mods = sorted(glob.glob("/opt/audacity/lib/audacity/modules/*")) + sorted(
        glob.glob("/usr/lib/x86_64-linux-gnu/audacity/modules/*")) + sorted(glob.glob("/usr/lib/audacity/modules/*"))
    cfg = HOME + "/.audacity-data/audacity.cfg"
    cfg2 = HOME + "/.config/audacity/audacity.cfg"
    version = dpkg_versions(["audacity"])["audacity"]
    if os.path.exists(cfg2):
        with open(cfg2, encoding="utf-8", errors="replace") as fh:
            m = re.search(r"\[Version\]\s*Major=(\d+)\s*Minor=(\d+)\s*Micro=(\d+)", fh.read())
        if m and os.path.exists("/opt/audacity/AppRun"):
            version = "%s (bundle /opt/audacity)" % ".".join(m.groups())
    return {"version": version, "launcher": shutil.which("audacity"), "modules": [os.path.basename(x) for x in mods],
            "cfg": cfg2 if os.path.exists(cfg2) else (cfg if os.path.exists(cfg) else None),
            "mod_script_pipe_enabled": file_has(cfg2, r"^mod-script-pipe=1") or file_has(cfg, r"^mod-script-pipe=1"),
            "pipes": sorted(glob.glob("/tmp/audacity_script_pipe.*"))}


def shotcut_facts():
    """Shotcut 26.9.27 from its bundle (/opt/shotcut/Shotcut.app) or the apt 22.01."""
    app = "/opt/shotcut/Shotcut.app"
    out = {"apt": dpkg_versions(["shotcut"])["shotcut"], "launcher": shutil.which("shotcut"),
           "bundle": os.path.exists(app + "/shotcut")}
    if out["bundle"]:
        out["melt"] = first_line("LD_LIBRARY_PATH=%s/lib %s/bin/melt --version 2>&1 | head -1" % (app, app))
        out["ffmpeg"] = first_line("LD_LIBRARY_PATH=%s/lib %s/bin/ffmpeg -version 2>/dev/null | head -1" % (app, app))
        log = HOME + "/.local/share/Meltytech/Shotcut/shotcut-log.txt"
        out["log"] = log if os.path.exists(log) else None
    return out


def thunderbird_facts():
    ini = HOME + "/.thunderbird/profiles.ini"
    profiles = sorted(glob.glob(HOME + "/.thunderbird/*.default*"))
    accounts = None
    for p in profiles:
        prefs = os.path.join(p, "prefs.js")
        if os.path.exists(prefs):
            with open(prefs, encoding="utf-8", errors="replace") as f:
                accounts = sorted(set(re.findall(r'"mail\.server\.(server\d+)\.hostname",\s*"([^"]*)"', f.read())))
    return {"version": first_line("thunderbird --version"), "profiles_ini": os.path.exists(ini), "profiles": profiles,
            "accounts": accounts}


def vscode_settings():
    """The user's VS Code settings.json keys (OSWorld's, plus the image's quiet keys from cuw)."""
    try:
        with open(HOME + "/.config/Code/User/settings.json", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        return {"error": str(e)[:200]}


VENV = "/opt/cuw/venvs/dev"


def venv_facts():
    """the project venv: its python, every package (pip freeze), matplotlib's default backend, torch's device."""
    py = VENV + "/bin/python"
    if not os.path.exists(py):
        return None
    code = ("import json, matplotlib, torch, sys; print(json.dumps({'python': sys.version.split()[0], "
            "'backend': matplotlib.get_backend(), 'torch': torch.__version__, 'cuda': torch.cuda.is_available()}))")
    rc, out = run("MPLCONFIGDIR=/tmp/cuw_facts_mpl %s -c %s" % (py, json.dumps(code)), timeout=60)
    try:
        info = json.loads(out.splitlines()[-1]) if rc == 0 else {"error": out[-300:]}
    except (ValueError, IndexError):
        info = {"error": out[-300:]}
    rc, freeze = run("%s -m pip list --format=freeze --disable-pip-version-check 2>/dev/null" % py, timeout=60)
    info["packages"] = dict(ln.split("==", 1) for ln in freeze.splitlines() if "==" in ln)
    info["path"] = VENV
    info["owner"] = first_line("stat -c %%U %s" % VENV)
    info["size"] = first_line("du -sh %s | cut -f1" % VENV)
    return info


def session_facts():
    """what a GUI session offers a scenario: the systemd user instance, the sound server and its monitor source,
 the git identity, logrotate, `python` in an interactive shell, python3 -m venv."""
    env = "XDG_RUNTIME_DIR=/run/user/%d DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%d/bus " % (os.getuid(), os.getuid())
    rc, info = run(env + "pactl info 2>&1")
    pa = dict(ln.split(": ", 1) for ln in info.splitlines() if ": " in ln) if rc == 0 else {"error": info[:200]}
    return {"systemd_user": first_line(env + "systemctl --user is-system-running 2>&1"),
            "linger": first_line("loginctl show-user %s -p Linger --value" % os.environ.get("USER", "user")),
            "audio": {"server": pa.get("Server Name"), "version": pa.get("Server Version"),
                      "default_sink": pa.get("Default Sink"), "default_source": pa.get("Default Source"),
                      "sinks": [ln.split("\t")[1] for ln in run(env + "pactl list short sinks")[1].splitlines()
                                if "\t" in ln],
                      "sources": [ln.split("\t")[1] for ln in run(env + "pactl list short sources")[1].splitlines()
                                  if "\t" in ln]},
            "git": {k: first_line("git config --global %s" % k) for k in ("user.name", "user.email")},
            "logrotate": first_line("logrotate --version 2>&1 | head -1"),
            "interactive_python": first_line("bash -ic 'command -v python; python --version' 2>/dev/null | tr '\\n' ' '"),
            "python3_venv": first_line("d=$(mktemp -d) && /usr/bin/python3 -m venv $d/v && $d/v/bin/python -m pip "
                                       "--version; rc=$?; rm -rf $d; exit $rc", timeout=60)}


def main():
    f = {}
    rc, osr = run("cat /etc/os-release")
    f["os"] = {"pretty": next((ln.split("=", 1)[1].strip('"') for ln in osr.splitlines()
                               if ln.startswith("PRETTY_NAME=")), None),
               "kernel": first_line("uname -r"), "cpus": os.cpu_count(),
               "mem_mb": first_line("free -m | awk '/Mem:/{print $2}'"),
               "root_fs": first_line("df -h / | tail -1"), "timezone": first_line("timedatectl show -p Timezone --value"),
               "locale": os.environ.get("LANG") or first_line("locale | head -1"),
               "screen": first_line("xrandr 2>/dev/null | grep '\\*' | head -1"),
               "session_type": first_line("loginctl show-session $(loginctl | awk '/seat0/{print $1; exit}') -p Type --value")}
    f["python3"] = {"path": shutil.which("python3"), "version": sys.version.split()[0],
                    "usr_bin_python": first_line("/usr/bin/python --version"),
                    "pip": first_line("/usr/bin/python3 -m pip --version"),
                    "modules": py_modules(["uno", "websocket", "websockets", "requests", "PIL", "pyautogui", "Xlib",
                                           "numpy", "pyatspi", "gi", "dbus", "lxml", "openpyxl", "docx", "pptx",
                                           "cv2", "flask", "sqlite3", "psutil", "playwright", "pandas",
                                           "pygame"])}
    f["apps"] = {
        "libreoffice": first_line("soffice --version"),
        "chrome": chrome_facts(),
        "vscode": first_line("code --version 2>/dev/null | head -1"),
        "thunderbird": thunderbird_facts(),
        "gimp": gimp_facts(),
        "vlc": vlc_facts(),
        "audacity": audacity_facts(),
        "shotcut": shotcut_facts(),
        "melt": first_line("melt --version 2>&1 | head -1"),
        "handbrake_cli": first_line("HandBrakeCLI --version 2>/dev/null | head -1"),
        "handbrake_gtk": dpkg_versions(["handbrake"])["handbrake"],
        "ffmpeg": first_line("ffmpeg -version 2>/dev/null | head -1"),
        "ffprobe": shutil.which("ffprobe"),
        "gnome_terminal": dpkg_versions(["gnome-terminal"])["gnome-terminal"],
        "nautilus": dpkg_versions(["nautilus"])["nautilus"],
        "vscode_user_settings": vscode_settings(),
        "shotcut_layouts": sorted(glob.glob("/opt/cuw/layouts/*")),
        "git_global_config": first_line("git config --global -l 2>/dev/null | head -1") or None,
    }
    f["dpkg"] = dpkg_versions(["libreoffice-calc", "libreoffice-writer", "libreoffice-impress", "python3-uno",
                               "google-chrome-stable", "code", "thunderbird", "gimp", "vlc", "audacity", "shotcut",
                               "melt", "handbrake", "handbrake-cli", "ffmpeg", "dovecot-imapd", "postfix",
                               "socat", "sqlite3", "xdotool", "wmctrl", "libnotify-bin", "fonts-dejavu-core",
                               "fonts-liberation", "fonts-noto-core", "fonts-roboto", "fonts-open-sans",
                               "cloud-guest-utils", "python3-websocket", "python3-pip", "python3-pygame",
                               "python3.10", "python3.10-venv", "python3-pip-whl", "python3-setuptools-whl",
                               "logrotate", "pulseaudio", "pulseaudio-utils", "pipewire"])
    f["venv"] = venv_facts()
    f["session"] = session_facts()
    f["snaps"] = [ln.split()[0] for ln in run("snap list 2>/dev/null")[1].splitlines()[1:] if ln.strip()]
    f["tools"] = {t: shutil.which(t) for t in ["xdotool", "wmctrl", "gdbus", "gsettings", "notify-send", "xwininfo",
                                                "xrandr", "socat", "curl", "sqlite3", "git", "ffmpeg", "melt",
                                                "HandBrakeCLI", "code", "google-chrome", "gimp", "vlc", "audacity",
                                                "shotcut", "thunderbird", "soffice", "fc-list"]}
    f["fonts"] = {"families": int(first_line("fc-list : family | sort -u | wc -l") or 0)
                  if first_line("fc-list : family | sort -u | wc -l").isdigit() else None}
    f["services"] = {s: first_line("systemctl is-active %s" % s) for s in
                     ["osworld", "unattended-upgrades", "packagekit", "snapd", "postfix", "dovecot", "cuw-sites"]}
    f["hosts"] = [ln for ln in run("cat /etc/hosts")[1].splitlines() if ".test" in ln]
    f["server"] = {"pyxcursor_sha256": first_line("sha256sum /home/user/server/pyxcursor.py | cut -d' ' -f1"),
                   "main_sha256": first_line("sha256sum /home/user/server/main.py | cut -d' ' -f1")}
    f["unprivileged_port_start"] = first_line("sysctl -n net.ipv4.ip_unprivileged_port_start")
    f["cuw_manifest"] = None
    try:
        with open("/etc/cuw/manifest.json", encoding="utf-8") as fh:
            f["cuw_manifest"] = json.load(fh)
    except (OSError, ValueError):
        pass
    print(json.dumps(f, sort_keys=True))


if __name__ == "__main__":
    main()
