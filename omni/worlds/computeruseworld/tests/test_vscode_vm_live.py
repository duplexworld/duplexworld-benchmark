# live smoke test of the vscode backend on a ComputerUseWorld VM (VS Code 1.85.1 of OSWorld's image) through core.py; opt in with CUW_B06_VM_SLOT
"""vscode backend on the real VM. Skipped unless CUW_B06_VM_SLOT names a running VM slot.

Plain version: install the bridge as provisioning would (vscode.setup_bridge, which also turns on the editor's
accessibility tree), start VS Code the way config/apps.yaml does, then drive every agent tool through core.run
and check the result on the VM's disk; `locate` is checked by clicking where it points and reading back the
cursor's line. Helpers and the run instructions are in test_os_vm_live.py.
"""
import importlib.util
import json
import os
import time

import pytest

_spec = importlib.util.spec_from_file_location(
    "b06_vm_live", os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_os_vm_live.py"))
h = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(h)
live = h.live
P = "/home/user/b06_vsc"
DATA = "".join("line_%d = %d\n" % (i, i * i) for i in range(1, 121))


@pytest.fixture(scope="module")
def vm():
    v = h.get_vm()
    v.ok("os.setup")
    r = v.ok("vscode.setup_bridge")
    assert r["accessibility"]["argv_json"].endswith("/.vscode/argv.json")
    v.sh("pkill -f '[/]usr/share/code/code'; sleep 2; rm -rf %s; mkdir -p %s" % (P, P))
    v.c.upload_bytes(DATA.encode(), P + "/data.py")
    v.c.launch("code %s" % P, shell=True)  # config/apps.yaml: code {path}
    assert v.wait(lambda: (v.op("vscode.probe")["receipt"] or {}).get("bridge"), timeout=40), "the bridge did not start"
    time.sleep(2)
    return v


def cursor(vm):
    return vm.ok("vscode.snapshot")["window"]["active"]["cursor"][0]


def click_lands_on(vm, anchor, want_line):
    r = vm.ok("vscode.locate", anchor=anchor)
    assert r["visible"], r
    vm.x("xdotool mousemove %d %d click 1" % tuple(r["aim"]))
    time.sleep(0.4)
    assert cursor(vm) == want_line, (anchor, r)
    return r


@live
def test_bridge_runs_on_vscode_185(vm):
    p = vm.ok("vscode.probe")
    assert p["bridge"]["vscode"].startswith("1.") and p["bridge_installed"]
    s = vm.ok("vscode.snapshot")
    assert s["settings"].get("editor.accessibilitySupport") == "off"
    assert any(e["id"] == "cuw.desktop-bridge" for e in s["extensions"])


@live
def test_files_edits_open_rename(vm):
    vm.ok("vscode.create_file", path="~/b06_vsc/main.py", text="def main():\n    print(1)\n\nmain()\n")
    assert vm.fail("vscode.create_file", path="~/b06_vsc/main.py", text="x") == "app_error"
    # main.py is in front and data.py is not open: the edit shows data.py at the changed line
    assert vm.ok("vscode.snapshot")["window"]["active"]["path"] == P + "/main.py"
    vm.ok("vscode.edit_file", path="~/b06_vsc/data.py", action="replace_text", find="line_61 = 3721",
          replace_with="line_61 = 0")
    act = vm.ok("vscode.snapshot")["window"]["active"]
    assert act["path"] == P + "/data.py" and act["cursor"][0] == 61, act
    assert any(a <= 61 <= b for a, b in act["visible_ranges"]), act
    r = vm.ok("vscode.open", path="~/b06_vsc/data.py", how="editor", line=60)
    assert r["summary"] == "Opened data.py in the editor at line 60."
    vm.ok("vscode.edit_file", path="~/b06_vsc/data.py", action="replace_lines", start_line=62, end_line=63,
          text="# two lines replaced")
    vm.ok("vscode.edit_file", path="~/b06_vsc/data.py", action="insert_lines", after_line=0, text="# top")
    assert vm.fail("vscode.edit_file", path="~/b06_vsc/data.py", action="replace_text", find="nope",
                   replace_with="x") == "not_found"
    text = vm.sh("cat %s/data.py" % P).split("\n")
    assert text[0] == "# top" and text[61] == "line_61 = 0" and text[62] == "# two lines replaced"
    s = vm.ok("vscode.snapshot")["window"]
    assert s["dirty"] == [] and s["active"]["path"] == P + "/data.py"  # saved, and shown in the editor
    vm.ok("vscode.rename_file", path="~/b06_vsc/main.py", new_name="app.py")
    assert vm.sh("ls %s" % P).split() == ["app.py", "data.py"]
    tabs = [t["path"] for t in vm.ok("vscode.snapshot")["window"]["tabs"]]
    assert P + "/app.py" in tabs and P + "/main.py" not in tabs  # the tab followed the file


@live
def test_locate_points_at_the_right_line(vm):
    vm.ok("vscode.open", path="~/b06_vsc/data.py", how="editor", line=60)
    time.sleep(0.5)
    for line in (62, 45, 75):
        r = click_lands_on(vm, {"line": line}, line)
        assert r["method"].startswith("bridge+atspi")
    click_lands_on(vm, {"text": "line_61 = 0"}, 62)
    # the cursor scrolled out of view: rows are counted from the first visible line
    vm.ok("vscode.admin_command", id="editorScroll", args=[{"to": "down", "by": "line", "value": 37}])
    time.sleep(0.5)
    r = click_lands_on(vm, {"line": 100}, 100)
    off = vm.ok("vscode.locate", anchor={"line": 5})
    assert off["visible"] is False and off["reason"] == "off_screen"
    e = vm.ok("vscode.locate", anchor={"explorer_item": "data.py"})
    t = vm.ok("vscode.locate", anchor={"tab": "app.py"})
    assert e["visible"] and t["visible"] and e["rect"][0] < t["rect"][0]


@live
def test_settings_keybindings_extension(vm):
    vm.ok("vscode.set_setting", key="files.autoSave", value='"afterDelay"', scope="workspace")
    vm.ok("vscode.set_setting", key="editor.wordWrapColumn", value="100", scope="user")
    vm.ok("vscode.set_keybinding", action="add", key="ctrl+j", command="workbench.action.focusActiveEditorGroup",
          when="terminalFocus")
    assert json.loads(vm.sh("cat %s/.vscode/settings.json" % P)) == {"files.autoSave": "afterDelay"}
    user = json.loads(vm.sh("cat ~/.config/Code/User/settings.json"))
    assert user["editor.wordWrapColumn"] == 100 and user["editor.accessibilitySupport"] == "off"
    kb = json.loads(vm.sh("cat ~/.config/Code/User/keybindings.json"))
    assert {"key": "ctrl+j", "command": "workbench.action.focusActiveEditorGroup", "when": "terminalFocus"} in kb
    vm.ok("vscode.set_setting", key="editor.wordWrapColumn", scope="user", remove=True)
    import sys
    sys.path.insert(0, str(h.WORLD / "src" / "vm" / "app_ops"))
    import vscode as vs  # noqa: E402
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = vs.build_vsix({"name": "test", "version": "0.0.1", "engines": {"vscode": "^1.60.0"},
                           "main": "./extension.js"}, {"extension.js": "exports.activate = function () {};"},
                          os.path.join(d, "test.vsix"))
        vm.c.upload(p, "/home/user/test.vsix")
    vm.ok("vscode.install_extension", vsix_path="/home/user/test.vsix")
    assert "undefined_publisher.test" in vm.sh("code --list-extensions")


@live
def test_integrated_terminal_exit_status(vm):
    r = vm.op("vscode.run_in_terminal", command="(exit 5)", new_terminal=True)
    if r["receipt"]["state"] == "running":  # a new terminal's shell can take a few seconds: poll, as the bridge does
        p = r["detail"]["poll"]
        r = vm.op(p["op"], wait_s=10, **p["args"])
    assert r["receipt"]["state"] == "completed" and r["receipt"]["command_state"] == "failed", r
    assert "exit_status" not in r["receipt"] and r["detail"]["exit_status"] == 5, r
    r = vm.done("vscode.run_in_terminal", command="python3 -c 'print(42)'")
    assert r["_exit"] == 0 and r["command_state"] == "succeeded"
    r = vm.op("vscode.run_in_terminal", command="sleep 10; echo done")
    assert r["receipt"]["state"] == "running"
    done = vm.done(r["detail"]["poll"]["op"], wait_s=15, **r["detail"]["poll"]["args"])
    assert done["_exit"] == 0


FOCUSED = """import sys; sys.path.insert(0, "/home/user/.cuw/cuw_app_ops"); import vscode as vs
info = vs.bridge_or_none(); print(vs.bridge_call(info, "state")["focused"])"""


@live
def test_vscode_knows_it_has_the_focus_after_the_terminal(vm):
    """VS Code 1.85 misses the focus event in some switches from GNOME Terminal (measured 1 to 4 of 10): the os
 tool leaves the terminal in front, a later activation of VS Code then runs vscode.ensure_focused, and VS Code
 must end every round knowing it has the focus (else its git extension stops refreshing)."""
    vm.ok("os.open_terminal", folder="~")
    code = vm.x("xdotool search --class code | tail -1")
    missed = 0
    for i in range(8):
        r = vm.done("os.run_command", command="true")
        assert r["_exit"] == 0 and "@" in vm.active_title()
        vm.x("wmctrl -i -a %s" % hex(int(code)))  # as focus_window does
        time.sleep(0.6)
        missed += vm.c.run_python(FOCUSED).get("output", "").strip() != "True"
        e = vm.ok("vscode.ensure_focused")
        assert e["focused"] is True, (i, e)
    print("VS Code missed the focus in %d of 8 switches; ensure_focused fixed each" % missed)


@live
def test_open_folder_in_the_window_and_add_to_workspace(vm):
    vm.sh("mkdir -p ~/b06_vsc2 && echo a > ~/b06_vsc2/a.txt")
    vm.ok("vscode.open", path="~/b06_vsc2", how="add_to_workspace")
    assert "/home/user/b06_vsc2" in vm.ok("vscode.snapshot")["window"]["folders"]


@live
def test_integrated_terminal_program_waiting_for_input_ends_the_call(vm):
    """in VS Code's terminal: input waits for keys, so the call ends with command_state; the
 answer typed next completes with its exit status."""
    r = vm.op("vscode.run_in_terminal", command="python3 -c \"import sys; n = input('n? '); sys.exit(int(n))\"",
              new_terminal=True)
    assert r["receipt"]["state"] == "completed" and r["receipt"]["command_state"] == "waiting_for_input", r
    r = vm.done("vscode.run_in_terminal", command="3")
    assert r["state"] == "completed" and r["_exit"] == 3 and r["command_state"] == "failed", r


# ------------------------------------------------------------------ loop 3: reload from disk, which tools come forward
@live
def test_vscode_shows_a_file_changed_on_disk(vm):
    """ide_multi_2's need: the build (or an os command) changes stop_aliases.csv on disk while VS Code shows it;
 VS Code's editor must show the new text (it reloads a file with no unsaved changes)."""
    vm.sh("printf 'old,new\\nMKSQ,MKS1\\n' > %s/stop_aliases.csv" % P)
    vm.ok("vscode.open", path="~/b06_vsc/stop_aliases.csv")
    vm.done("os.run_command", command="echo 'XQ1,XQ2' >> %s/stop_aliases.csv" % P)
    code = ("import sys, json; sys.path.insert(0, '/home/user/.cuw/cuw_app_ops'); import vscode as vs; "
            "i = vs.bridge_or_none(); print(json.dumps(vs.bridge_call(i, 'doc', {'path': '%s/stop_aliases.csv'})))"
            % P)
    got = vm.wait(lambda: "XQ1,XQ2" in (vm.c.run_python(code).get("output") or ""), timeout=10)
    assert got, "VS Code did not reload the file changed on disk"
    s = vm.ok("vscode.snapshot")["window"]
    assert P + "/stop_aliases.csv" not in (s["dirty"] or [])


def _front_after(vm, fn):
    """Put GNOME Terminal in front, run fn, and say whether VS Code came to the front."""
    vm.x("wmctrl -x -a gnome-terminal")
    time.sleep(0.6)
    before = vm.active_title()
    fn()
    time.sleep(1.0)
    after = vm.active_title()
    return "Visual Studio Code" in after and "Visual Studio Code" not in before, before, after


@live
def test_which_vscode_tools_bring_vscode_to_the_front(vm):
    """the front map in tools/apps/vscode/notes.yaml is measured here, with the bridge up."""
    vm.ok("os.open_terminal", folder="~")
    vm.sh("echo a > %s/front.txt" % P)
    cases = {
        "vscode_open (editor)": lambda: vm.ok("vscode.open", path="~/b06_vsc/front.txt", line=1),
        "vscode_edit_file": lambda: vm.ok("vscode.edit_file", path="~/b06_vsc/front.txt", action="replace_text",
                                          find="a", replace_with="b"),
        "vscode_create_file": lambda: vm.ok("vscode.create_file", path="~/b06_vsc/front2.txt", text="x\n"),
        "vscode_rename_file": lambda: vm.ok("vscode.rename_file", path="~/b06_vsc/front2.txt", new_name="front3.txt"),
        "vscode_set_setting": lambda: vm.ok("vscode.set_setting", key="editor.rulers", value="[80]"),
        "vscode_set_keybinding": lambda: vm.ok("vscode.set_keybinding", key="ctrl+alt+j",
                                               command="workbench.action.focusActiveEditorGroup"),
        "vscode_run_in_terminal": lambda: vm.done("vscode.run_in_terminal", command="true"),
        "vscode_install_extension": lambda: vm.ok("vscode.install_extension", vsix_path="/home/user/test.vsix"),
        "vscode_open (add_to_workspace)": lambda: vm.ok("vscode.open", path="~/b06_vsc3", how="add_to_workspace"),
        "vscode_open (window)": lambda: vm.ok("vscode.open", path="~/b06_vsc", how="window"),
    }
    vm.sh("mkdir -p ~/b06_vsc3")
    if "test.vsix" not in vm.sh("ls /home/user"):
        cases.pop("vscode_install_extension")
    seen = {}
    for name, fn in cases.items():
        seen[name] = _front_after(vm, fn)
        print("%-24s front=%s  (%r -> %r)" % (name, seen[name][0], seen[name][1], seen[name][2]))
    # what tools/apps/vscode/notes.yaml's front map says
    for name in ("vscode_edit_file", "vscode_rename_file", "vscode_set_setting", "vscode_set_keybinding",
                 "vscode_run_in_terminal", "vscode_install_extension"):
        assert name not in seen or seen[name][0] is False, (name, seen[name])
    for name in ("vscode_open (editor)", "vscode_create_file", "vscode_open (add_to_workspace)",
                 "vscode_open (window)"):
        assert seen[name][0] is True, (name, seen[name])
