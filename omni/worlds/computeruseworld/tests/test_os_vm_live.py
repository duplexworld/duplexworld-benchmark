# live smoke test of the os backend on a ComputerUseWorld VM through core.py and /run_python; opt in with CUW_B06_VM_SLOT
"""os backend on the real VM. Skipped unless CUW_B06_VM_SLOT names a running VM slot.

Plain version: the same path a call uses. The app_ops package is uploaded to the VM, every request goes through
core.run inside /run_python, and the results are checked on the VM's own disk, settings and screen. The visible
terminal is GNOME Terminal on GNOME Shell (no tmux in the image), so lines are typed with xdotool.

Run (slot 25 is the owner, docs/VM.md):
 scripts/vm_up.sh 25 --owner b06 --fresh
 CUW_B06_VM_SLOT=25 $PY -m pytest../worlds/computeruseworld/tests/test_os_vm_live.py \../worlds/computeruseworld/tests/test_vscode_vm_live.py -q -p no:cacheprovider
 scripts/vm_down.sh 25 --owner b06

This file also holds the helpers test_vscode_vm_live.py imports. The tests change the VM (files under
~/b06_live, gsettings, a terminal window): use a fresh VM.
"""
import json
import os
import sys
import time
from pathlib import Path

import pytest

WORLD = Path(__file__).resolve().parents[1]
SLOT = os.environ.get("CUW_B06_VM_SLOT")
live = pytest.mark.skipif(not SLOT, reason="live VM test: set CUW_B06_VM_SLOT to a running VM's slot "
                                           "(scripts/vm_up.sh 25 --owner b06 --fresh)")
T = "/home/user/b06_live"


class VM(object):
    """A ComputerUseWorld VM, reached the way the harness reaches it."""

    def __init__(self, slot):
        sys.path.insert(0, str(WORLD / "src" / "vm" / "setup"))
        from vmclient import VMClient, slot_url  # noqa: E402
        from executor import tar_dirs  # noqa: E402
        self.c = VMClient(slot_url(int(slot)))
        assert self.c.alive(), "no VM answers at slot %s" % slot
        self.c.upload_bytes(tar_dirs([(WORLD / "src" / "vm" / "app_ops", "cuw_app_ops")]), "/tmp/cuw/cuw_app_ops.tgz")
        self.sh("mkdir -p /home/user/.cuw && rm -rf /home/user/.cuw/cuw_app_ops && "
                "tar xzf /tmp/cuw/cuw_app_ops.tgz -C /home/user/.cuw")

    def op(self, name, **args):
        """One request through core.run, as the harness sends it; returns core's reply."""
        req = json.dumps({"op": name, "args": args, "lock_wait_s": 10})
        code = ("import sys; sys.path.insert(0, '/home/user/.cuw'); from cuw_app_ops import core; "
                "print(core.run(%r))" % req)
        out = self.c.run_python(code, timeout=40).get("output") or ""
        for line in reversed(out.strip().splitlines()):
            try:
                return json.loads(line)
            except ValueError:
                continue
        raise AssertionError("no reply from %s: %r" % (name, out[-400:]))

    def ok(self, name, **args):
        r = self.op(name, **args)
        assert r["ok"] and r["status"] == "completed", r
        return r["receipt"]

    def done(self, name, **args):
        """ok, for a terminal op: its receipt names no exit status (one bit, ); the status the
 records keep (detail.exit_status) is added as _exit for the test."""
        r = self.op(name, **args)
        assert r["ok"] and r["status"] == "completed", r
        assert "exit_status" not in r["receipt"], r
        out = dict(r["receipt"])
        out["_exit"] = (r.get("detail") or {}).get("exit_status")
        return out

    def fail(self, name, **args):
        r = self.op(name, **args)
        assert not r["ok"] and r["status"] == "failed", r
        return r["error"]["code"]

    def sh(self, script, timeout=60):
        d = self.c.sh(script, timeout=timeout)
        return ((d.get("output") or "") + (d.get("error") or "")).strip()

    def x(self, script):
        return self.sh("DISPLAY=:0 " + script)

    def active_title(self):
        return self.x("xdotool getactivewindow getwindowname")

    def wait(self, fn, timeout=20.0, step=0.5):
        t0 = time.time()
        while time.time() - t0 < timeout:
            v = fn()
            if v:
                return v
            time.sleep(step)
        return None


_VM = {}


def get_vm():
    if "vm" not in _VM:
        _VM["vm"] = VM(SLOT)
    return _VM["vm"]


@pytest.fixture(scope="module")
def vm():
    v = get_vm()
    v.ok("os.setup")
    v.sh("rm -rf %s && mkdir -p %s/a/b && echo one > %s/a/one.txt && echo two > %s/a/b/two.txt && "
         "echo x > %s/a/b/p.jpg" % (T, T, T, T, T))
    return v


# ------------------------------------------------------------------ the visible terminal
@live
def test_terminal_exit_status_running_poll_and_interrupt(vm):
    vm.ok("os.open_terminal", folder="~")
    assert vm.wait(lambda: "gnome-terminal" in vm.sh("wmctrl -lx").lower())
    r = vm.done("os.run_command", command="echo b06-mark-one; ls %s" % T)
    assert r["state"] == "completed" and r["_exit"] == 0 and r["command_state"] == "succeeded"
    assert "b06-mark-one" not in json.dumps(r)  # a receipt, never the output
    r = vm.done("os.run_command", command="false")
    assert r["_exit"] == 1 and r["command_state"] == "failed"
    r = vm.op("os.run_command", command="sleep 11; echo slept")
    assert r["receipt"]["state"] == "running" and r["detail"]["poll"]["op"] == "os.command_status"
    poll = r["detail"]["poll"]
    done = vm.done(poll["op"], wait_s=15, **poll["args"])
    assert done["state"] == "completed" and done["_exit"] == 0
    r = vm.op("os.run_command", command="sleep 100")
    assert r["receipt"]["state"] == "running"
    poll = r["detail"]["poll"]
    p1 = vm.op(poll["op"], **poll["args"])  # a poll answers at once: it holds the VM lock for milliseconds
    assert p1["receipt"]["state"] == "running" and p1["ms"] < 1000, p1
    late = dict(poll["args"], since=poll["args"]["since"] - 61)  # as if typed 61 s ago: the poll ends
    p2 = vm.ok(poll["op"], **late)
    assert p2["state"] == "completed" and p2["command_state"] == "running" and "exit_status" not in p2
    r = vm.ok("os.run_command", command="", interrupt_first=True)
    assert "stopped the running program" in r["summary"]
    # a line typed into a program that is waiting for input
    assert vm.ok("os.run_command", command='read -p "Name? " n; echo hi-$n')["state"] == "running"
    assert vm.done("os.run_command", command="b06")["_exit"] == 0


@live
def test_terminal_text_locate_matches_the_terminal(vm):
    vm.ok("os.run_command", command="echo b06-locate-me")
    r = vm.ok("os.locate", anchor={"terminal_text": "b06-locate-me", "occurrence": "last"})
    assert r["visible"] and r["method"] == "atspi"
    x0, y0, x1, y1 = r["rect"]
    w = vm.ok("os.locate", anchor={"window": "gnome-terminal"})
    assert w["method"] == "xwininfo"
    wx0, wy0, wx1, wy1 = w["rect"]  # the window as seen: GTK's invisible shadow taken off
    assert wx0 <= x0 < x1 <= wx1 and wy0 <= y0 < y1 <= wy1
    assert x0 - wx0 < 12  # the prompt starts at the window's left edge (no shadow margin left over)
    assert 9 * 13 * 0.6 < x1 - x0 < 13 * 13 * 1.0 and 12 <= y1 - y0 <= 30  # 13 characters, one text row
    assert vm.fail("os.locate", anchor={"terminal_text": "no-such-text-b06"}) == "not_found"


@live
def test_the_terminal_comes_to_the_front(vm):
    """The terminal is behind another window: the line lands and the terminal stays in front, as for a person, so
 the output is on screen; restore_focus (setup and tests only) gives the front back to the other window."""
    vm.c.launch("gnome-text-editor || gedit", shell=True)
    other = vm.wait(lambda: [t for t in [vm.active_title()] if "terminal" not in t.lower() and "@" not in t],
                    timeout=15)
    if not other:
        pytest.skip("no second window to put in front")
    r = vm.done("os.run_command", command="touch %s/focus_ok" % T)
    assert r["_exit"] == 0 and vm.sh("ls %s/focus_ok" % T).endswith("focus_ok")
    assert "@" in vm.active_title()  # GNOME Terminal's title: user@user-virtual-machine: <folder>
    vm.x("wmctrl -a %s" % json.dumps(other[0]))
    assert vm.wait(lambda: vm.active_title() == other[0], timeout=5)
    r = vm.done("os.run_command", command="touch %s/focus_ok2" % T, restore_focus=True)
    assert r["_exit"] == 0 and vm.active_title() == other[0]
    vm.sh("pkill -f '[g]nome-text-editor'; pkill -f '[g]edit'")


# ------------------------------------------------------------------ files, the trash, archives, permissions
@live
def test_file_operations_on_the_vm(vm):
    vm.ok("os.create_folder", path="~/b06_live/out")
    r = vm.op("os.copy", sources=["~/b06_live/a/**/*.txt"], destination="~/b06_live/out")
    assert r["detail"]["count"] == 2 and r["receipt"]["summary"] == "Copied the matching items into ~/b06_live/out."
    vm.ok("os.move", sources=["~/b06_live/out/one.txt"], destination="~/b06_live/out/uno.txt")
    vm.ok("os.archive", action="compress", archive="~/b06_live/a.tar.gz", paths=["~/b06_live/a"])
    vm.ok("os.archive", action="extract", archive="~/b06_live/a.tar.gz", destination="~/b06_live/ex")
    vm.ok("os.set_permissions", paths=["~/b06_live/a"], mode="go-rwx", recursive=True)
    vm.ok("os.trash", action="move_to_trash", paths=["~/b06_live/out/uno.txt"])
    assert "uno.txt" in vm.sh("gio list trash://")
    vm.ok("os.trash", action="restore", paths=["uno.txt"])
    assert vm.fail("os.copy", sources=["~/b06_live/nope"], destination="~/b06_live/out") == "not_found"
    got = vm.sh("cd %s && find . | sort && stat -c '%%a %%n' a a/one.txt" % T).split("\n")
    for want in ("./ex/a/b/two.txt", "./out/two.txt", "./out/uno.txt", "700 a", "600 a/one.txt"):
        assert want in got, (want, got)


@live
def test_gsettings_on_the_vm(vm):
    key = ("org.gnome.desktop.interface", "color-scheme")
    vm.ok("os.set_setting", schema=key[0], key=key[1], value="prefer-dark")  # an unquoted word, as people say it
    assert vm.sh("gsettings get %s %s" % key) == "'prefer-dark'"
    vm.ok("os.set_setting", schema="org.gnome.desktop.interface", key="text-scaling-factor", value="1.25")
    assert vm.sh("gsettings get org.gnome.desktop.interface text-scaling-factor") == "1.25"
    vm.ok("os.set_setting", schema="org.gnome.desktop.interface", key="text-scaling-factor", value="", reset=True)
    vm.ok("os.set_setting", schema=key[0], key=key[1], value="", reset=True)
    assert vm.fail("os.set_setting", schema="org.gnome.nope", key="x", value="1") == "not_found"


@live
def test_snapshot_on_the_vm(vm):
    s = vm.ok("os.snapshot", paths=["~/b06_live"])
    assert any(p.endswith("/b06_live/out/two.txt") for p in s["files"])
    assert s["terminals"] and all("busy" in t for t in s["terminals"])
    assert any("gnome-terminal" in w["wm_class"].lower() for w in s["windows"])


# ------------------------------------------------------------------ loop 2: labels, D0 guard, programs that never end
@live
def test_settings_labels_name_real_keys_on_the_vm(vm):
    """Every Settings-app label of os_set_setting names a key GNOME 42 on the VM has, and a few are set by label."""
    sys.path.insert(0, str(WORLD / "src" / "vm" / "app_ops"))
    import os_desktop as osd  # noqa: E402
    for label, row in osd.SETTINGS_LABELS.items():
        for k in row["keys"]:
            out = vm.sh("gsettings range %s %s >/dev/null && echo KEY_OK" % (row["schema"], k))
            assert out.endswith("KEY_OK"), (label, row["schema"], k, out)
    vm.ok("os.set_setting", setting="Large Text", value="on")
    assert vm.sh("gsettings get org.gnome.desktop.interface text-scaling-factor") == "1.25"
    vm.ok("os.set_setting", setting="Screen Blank", value="5 minutes")
    assert vm.sh("gsettings get org.gnome.desktop.session idle-delay") == "uint32 300"
    vm.ok("os.set_setting", setting="Style", value="Dark")
    assert vm.sh("gsettings get org.gnome.desktop.interface color-scheme") == "'prefer-dark'"
    vm.ok("os.set_setting", setting="Time Format", value="AM / PM")
    assert vm.sh("gsettings get org.gnome.desktop.interface clock-format") == "'12h'"
    vm.sh("cp /usr/share/backgrounds/warty-final-ubuntu.png %s/wall.png 2>/dev/null || "
          "convert -size 8x8 xc:red %s/wall.png 2>/dev/null || printf x > %s/wall.png" % (T, T, T))
    vm.ok("os.set_setting", setting="Background", value="%s/wall.png" % T)
    assert vm.sh("gsettings get org.gnome.desktop.background picture-uri") == "'file://%s/wall.png'" % T
    for label in ("Large Text", "Screen Blank", "Style", "Time Format", "Background"):
        vm.ok("os.set_setting", setting=label, value="", reset=True)
    assert vm.sh("gsettings get org.gnome.desktop.interface text-scaling-factor") == "1.0"


@live
def test_gui_input_is_refused_on_the_vm(vm):
    vm.sh("rm -f %s/d0_ran" % T)
    r = vm.op("os.run_command", command="xdotool mousemove 900 500 click 1 && touch %s/d0_ran" % T)
    assert not r["ok"] and r["error"]["code"] == "bad_argument" and "not allowed: GUI input" in r["error"]["message"]
    r = vm.op("vscode.run_in_terminal", command="wmctrl -a Code")
    assert not r["ok"] and "not allowed: GUI input" in r["error"]["message"]
    assert "d0_ran" not in vm.sh("ls %s" % T)


@live
def test_programs_that_wait_or_open_a_window_end_the_call(vm):
    """the call ends at once with command_state, so the lane is free for the next line."""
    vm.ok("os.open_terminal", folder="~")
    r = vm.op("os.run_command", command="cat")
    assert r["receipt"]["state"] == "completed" and r["receipt"]["command_state"] == "waiting_for_input", r
    assert not (r.get("detail") or {}).get("poll")
    vm.ok("os.run_command", command="", interrupt_first=True)
    # a sudo password prompt (echo off), answered by the next call
    r = vm.op("os.run_command", command="sudo -k; sudo -p 'Password: ' touch /tmp/b06_sudo_ok")
    assert r["receipt"]["command_state"] == "waiting_for_input", r
    r = vm.done("os.run_command", command="password")
    assert r["state"] == "completed" and r["_exit"] == 0, r
    assert vm.sh("ls /tmp/b06_sudo_ok").endswith("b06_sudo_ok")
    # a program in a window of its own (a GUI app started in the foreground)
    r = vm.op("os.run_command", command="zenity --info --text b06-window || xmessage b06-window")
    assert r["receipt"]["state"] == "completed" and r["receipt"]["command_state"] == "window", r
    vm.ok("os.run_command", command="", interrupt_first=True)
    # a working program is still followed by the poll
    r = vm.op("os.run_command", command="sleep 6")
    assert r["receipt"]["state"] == "running" and r["detail"]["poll"]["op"] == "os.command_status"
    ids = {r["receipt"]["id"]}
    done = vm.done(r["detail"]["poll"]["op"], wait_s=10, **r["detail"]["poll"]["args"])
    assert done["state"] == "completed" and done["_exit"] == 0
    ids.add(vm.ok("os.run_command", command="true")["id"])
    assert len(ids) == 2


# ------------------------------------------------------------------ loop 3: one bit, D0 routes, a long build, typing time
@live
def test_the_exit_status_is_one_bit_on_the_vm(vm):
    """`exit $(...)` reads a number off the disk; the agent gets only failed, the records get 14."""
    vm.sh("printf 'bug #14 food\\n' > %s/BUGS.md" % T)
    r = vm.op("os.run_command", command="bash -c 'exit $(grep -m1 -oP \"(?<=#)\\d+\" %s/BUGS.md)'" % T)
    assert r["receipt"]["command_state"] == "failed" and "14" not in json.dumps(r["receipt"]), r
    assert r["detail"]["exit_status"] == 14


@live
def test_the_python_route_to_the_mouse_is_refused_on_the_vm(vm):
    """python-xlib is in the image; its XTest route is refused in the terminal and in a file."""
    assert "ok" in vm.sh("python3 -c 'import Xlib.ext.xtest; print(\"ok\")'")  # the route is real on the VM
    vm.sh("rm -f %s/d0_py" % T)
    for line in ("python3 -c 'from Xlib.ext.xtest import fake_input' && touch %s/d0_py" % T,
                 "xdo''tool key ctrl+s && touch %s/d0_py" % T):
        r = vm.op("os.run_command", command=line)
        assert not r["ok"] and r["error"]["message"].startswith("not allowed: GUI input"), r
    r = vm.op("vscode.create_file", path="~/b06_live/click.py", text="from Xlib.ext.xtest import fake_input\n")
    assert not r["ok"] and r["error"]["message"].startswith("not allowed: GUI input"), r
    assert "d0_py" not in vm.sh("ls %s" % T) and "click.py" not in vm.sh("ls %s" % T)




@live
def test_typing_a_long_line_fits_the_op_budget(vm):
    """measure xdotool's typing time for the budget check (TYPE_DELAY_MS + TYPE_OVERHEAD_MS per
 character must not be below the real rate) and that a 1500-character line still runs under core."""
    line = "echo " + "b" * 1495
    t0 = time.time()
    r = vm.done("os.run_command", command="%s > /dev/null" % line)
    took = time.time() - t0
    assert r["_exit"] == 0, r
    per_char_ms = 1000.0 * took / len(line)
    print("typed %d characters in %.1f s (%.1f ms each)" % (len(line), took, per_char_ms))
    sys.path.insert(0, str(WORLD / "src" / "vm" / "app_ops"))
    import os_desktop as osd  # noqa: E402
    assert per_char_ms <= osd.TYPE_DELAY_MS + osd.TYPE_OVERHEAD_MS, per_char_ms


@live
def test_names_built_at_run_time_are_stopped_in_the_terminal(vm):
    """x$(echo do)tool and __import__('X' + 'lib') pass the line guard; the hook's stand-ins and
 import guard stop them in the visible terminal and log D0 events that os.snapshot reports. The backends'
 own xdotool, outside those shells, still works (the line itself is typed with it)."""
    vm.ok("os.setup")
    vm.ok("os.open_terminal", folder="~")  # a new shell reads the hook
    before = len(vm.ok("os.snapshot", paths=[T])["d0_events"])
    r = vm.done("os.run_command", command="x$(echo do)tool key ctrl+s")
    assert r["command_state"] == "failed" and r["_exit"] == 126, r
    r = vm.done("os.run_command", command="python3 -c \"__import__('X' + 'lib')\"")
    assert r["command_state"] == "failed", r
    assert vm.done("os.run_command", command="python3 -c 'import json'")["command_state"] == "succeeded"
    ev = vm.ok("os.snapshot", paths=[T])["d0_events"][before:]
    assert [(e["kind"], e["name"]) for e in ev] == [("program", "xdotool"), ("module", "Xlib")], ev
