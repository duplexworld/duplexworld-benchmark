# offline tests of the vscode backend (src/vm/app_ops/vscode.py): edits, JSONC settings, keybindings, the code CLI and the bridge protocol
import json
import os
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

APP_OPS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vm", "app_ops")
if APP_OPS not in sys.path:
    sys.path.insert(0, APP_OPS)
import os_desktop as osd  # noqa: E402
import vscode as vs  # noqa: E402


@pytest.fixture()
def home(tmp_path):
    h = tmp_path / "home" / "user"
    (h / "Desktop").mkdir(parents=True)
    (h / "project").mkdir()
    old = vs.HOME
    vs.configure(str(h))
    yield h
    vs.configure(old)


@pytest.fixture()
def fake_code(monkeypatch):
    calls = []

    def run_code(args, timeout=20.0):
        calls.append(list(args))
        if args and args[0] == "--install-extension":
            if "broken" in args[1]:
                return 1, "", "Failed Installing Extensions: broken.vsix"
            return 0, "Extension 'x.y' was successfully installed.", ""
        return 0, "", ""
    monkeypatch.setattr(vs, "run_code", run_code)
    return calls


def call(op, **args):
    return json.loads(vs.run({"op": op, "args": args}))


def ok(op, **args):
    out = call(op, **args)
    assert out["status"] in ("ok", "running"), out
    assert out["receipt"]["summary"]
    return out["receipt"]


def err(op, **args):
    out = call(op, **args)
    assert out["status"] == "error", out
    return out["error"]["reason"]


# ------------------------------------------------------------------ JSON with comments
def test_strip_jsonc_comments_and_trailing_commas():
    text = '''// Place your settings here
{
    "a": "http://x.test/*not a comment*/", // trailing
    /* block
       comment */
    "b": [1, 2, 3,],
    "c": {"d": "it's, fine",},
}
'''
    assert json.loads(vs.strip_jsonc(text)) == {"a": "http://x.test/*not a comment*/", "b": [1, 2, 3],
                                                "c": {"d": "it's, fine"}}
    assert json.loads(vs.strip_jsonc('{"q": "a \\" // b"}')) == {"q": 'a " // b'}


def test_parse_value():
    assert vs.parse_value("50") == 50
    assert vs.parse_value("true") is True
    assert vs.parse_value('"afterDelay"') == "afterDelay"
    assert vs.parse_value("Visual Studio Dark") == "Visual Studio Dark"
    assert vs.parse_value('{"**/__pycache__": true}') == {"**/__pycache__": True}


# ------------------------------------------------------------------ text edits
def test_replace_text_once_many_all():
    t = "a text\nanother text\n"
    new, w = vs.compute_edit(t, {"action": "replace_text", "find": "another", "replace_with": "one more"})
    assert new == "a text\none more text\n" and w["replaced"] == 1
    with pytest.raises(vs.AppOpError) as e:
        vs.compute_edit(t, {"action": "replace_text", "find": "text", "replace_with": "test"})
    assert e.value.code == "ambiguous" and "more than once" in e.value.message
    assert "2" not in e.value.message and e.value.extra["detail"] == {"count": 2}  # no count
    new, w = vs.compute_edit(t, {"action": "replace_text", "find": "text", "replace_with": "test",
                                 "all_occurrences": True})
    assert new == "a test\nanother test\n" and w["replaced"] == 2
    with pytest.raises(vs.AppOpError) as e:
        vs.compute_edit(t, {"action": "replace_text", "find": "zzz", "replace_with": ""})
    assert e.value.code == "not_found"


def test_replace_text_on_crlf_file():
    t = "line one\r\nline two\r\n"
    new, _ = vs.compute_edit(t, {"action": "replace_text", "find": "one\nline", "replace_with": "1\nLINE"})
    assert new == "line 1\r\nLINE two\r\n"


def test_replace_lines_indent_like_osworld_ec71221e():
    src = "def f():\nx = 1\ny = 2\nreturn x\n"
    new, w = vs.compute_edit(src, {"action": "replace_lines", "start_line": 2, "end_line": 3,
                                   "text": "\tx = 1\n\ty = 2"})
    assert new == "def f():\n\tx = 1\n\ty = 2\nreturn x\n" and w["lines"] == [2, 3]
    new, _ = vs.compute_edit(src, {"action": "replace_lines", "start_line": 4, "end_line": 4, "text": ""})
    assert new == "def f():\nx = 1\ny = 2\n"
    with pytest.raises(vs.AppOpError):
        vs.compute_edit(src, {"action": "replace_lines", "start_line": 3, "end_line": 9, "text": "x"})


def test_replace_last_line_without_newline():
    new, _ = vs.compute_edit("a\nb", {"action": "replace_lines", "start_line": 2, "end_line": 2, "text": "B"})
    assert new == "a\nB"


def test_insert_lines_top_middle_end():
    t = "one\ntwo"
    assert vs.compute_edit(t, {"action": "insert_lines", "after_line": 0, "text": "zero"})[0] == "zero\none\ntwo"
    assert vs.compute_edit(t, {"action": "insert_lines", "after_line": 1, "text": "1.5"})[0] == "one\n1.5\ntwo"
    assert vs.compute_edit(t, {"action": "insert_lines", "after_line": 2, "text": "three"})[0] == "one\ntwo\nthree\n"


def test_minimal_span_and_positions_utf16_and_crlf():
    old = "a\U0001F600b\r\nccc\r\n"
    new = "a\U0001F600B\r\nccc\r\n"
    s, e, repl = vs.minimal_span(old, new)
    assert (s, e, repl) == (2, 3, "B")
    assert vs.offset_to_pos(old, s) == (0, 3)  # the emoji counts 2 in UTF-16, as in VS Code
    old2 = "x\r\ny\r\n"
    new2 = "x\r\nNEW\r\ny\r\n"
    s, e, repl = vs.minimal_span(old2, new2)
    assert old2[:s] + repl + old2[e:] == new2
    assert not (0 < s < len(old2) and old2[s - 1] == "\r" and old2[s] == "\n")


# ------------------------------------------------------------------ file ops without the bridge
def test_edit_file_on_disk(home):
    f = home / "Desktop" / "vscode_replace_text.txt"
    f.write_text("This is text.\nMore text here.\n")
    out = call("vscode.edit_file", path="~/Desktop/vscode_replace_text.txt", action="replace_text", find="text",
               replace_with="test", all_occurrences=True)
    assert out["detail"]["via"] == "disk" and out["receipt"]["replaced"] == 2
    assert f.read_text() == "This is test.\nMore test here.\n"
    r = ok("vscode.edit_file", path="~/Desktop/vscode_replace_text.txt", action="replace_text", find="test",
           replace_with="test", all_occurrences=True)
    assert r["changed"] is False
    assert err("vscode.edit_file", path="~/Desktop/missing.txt", action="replace_text", find="a",
               replace_with="b") == "not_found"
    assert err("vscode.edit_file", path="~/Desktop/vscode_replace_text.txt", action="explode") == "bad_argument"


def test_create_rename_open_install(home, fake_code):
    r = ok("vscode.create_file", path="~/Desktop/test.py", text="")
    assert r["created"] and (home / "Desktop" / "test.py").read_text() == ""
    assert fake_code[-1] == ["-r", str(home / "Desktop" / "test.py")]
    assert err("vscode.create_file", path="~/Desktop/test.py", text="x") == "exists"
    ok("vscode.create_file", path="~/Desktop/test.py", text="print(1)\n", overwrite=True)
    assert (home / "Desktop" / "test.py").read_text() == "print(1)\n"
    r = ok("vscode.rename_file", path="~/Desktop/test.py", new_name="main.py")
    assert r["summary"] == "Renamed test.py to main.py." and (home / "Desktop" / "main.py").exists()
    assert err("vscode.rename_file", path="~/Desktop/nope.py", new_name="x.py") == "not_found"
    ok("vscode.open", path="~/Desktop/main.py", how="editor", line=40)
    assert fake_code[-1] == ["-r", "-g", "%s:40:1" % (home / "Desktop" / "main.py")]
    ok("vscode.open", path="~/project", how="window")
    assert fake_code[-1] == ["-r", str(home / "project")]
    (home / "data1").mkdir()
    ok("vscode.open", path="~/data1", how="add_to_workspace")
    assert fake_code[-1] == ["-a", str(home / "data1")]
    assert err("vscode.open", path="~/project", how="editor") == "bad_argument"
    assert err("vscode.open", path="~/Desktop/main.py", how="window") == "bad_argument"
    assert err("vscode.open", path="~/nope", how="editor") == "not_found"
    (home / "test.vsix").write_bytes(b"PK")
    ok("vscode.install_extension", vsix_path="~/test.vsix")
    assert fake_code[-1] == ["--install-extension", str(home / "test.vsix")]
    (home / "broken.vsix").write_bytes(b"PK")
    assert err("vscode.install_extension", vsix_path="~/broken.vsix") == "failed"
    assert err("vscode.install_extension", vsix_path="ms-python.python") == "bad_argument"


# ------------------------------------------------------------------ settings and keybindings
def test_user_settings_like_osworld(home):
    settings = home / ".config" / "Code" / "User" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{\n  // keep\n  "editor.fontSize": 14,\n}\n')
    ok("vscode.set_setting", key="editor.wordWrapColumn", value="50", scope="user")
    ok("vscode.set_setting", key="files.autoSave", value="afterDelay", scope="user")
    ok("vscode.set_setting", key="files.autoSaveDelay", value="500", scope="user")
    ok("vscode.set_setting", key="files.exclude", value='{"**/__pycache__": true}', scope="user")
    ok("vscode.set_setting", key="python.analysis.diagnosticSeverityOverrides",
       value='{"reportMissingImports": "none"}', scope="user")
    data = json.loads(settings.read_text())  # strict JSON, as OSWorld's check_json_settings reads it
    assert data["editor.wordWrapColumn"] == 50 and data["files.autoSaveDelay"] == 500
    assert data["files.autoSave"] == "afterDelay" and data["files.exclude"] == {"**/__pycache__": True}
    assert data["editor.fontSize"] == 14
    r = ok("vscode.set_setting", key="files.autoSaveDelay", value="500", scope="user")
    assert r["changed"] is False
    ok("vscode.set_setting", key="editor.fontSize", scope="user", remove=True)
    assert "editor.fontSize" not in json.loads(settings.read_text())
    assert err("vscode.set_setting", key="x", scope="everywhere", value="1") == "bad_argument"
    assert err("vscode.set_setting", key="x", scope="user") == "bad_argument"


def test_workspace_settings_folder_and_workspace_file(home):
    ok("vscode.set_setting", key="editor.tabSize", value="2", scope="workspace", folder="~/project")
    assert json.loads((home / "project" / ".vscode" / "settings.json").read_text()) == {"editor.tabSize": 2}
    ws = home / "proj.code-workspace"
    ws.write_text('{"folders": [{"path": "project"}], "settings": {}}')
    storage = home / ".config" / "Code" / "User" / "globalStorage" / "storage.json"
    storage.parent.mkdir(parents=True)
    storage.write_text(json.dumps({"windowsState": {"lastActiveWindow": {
        "workspaceIdentifier": {"configURIPath": "file://" + str(ws)}}}}))
    ok("vscode.set_setting", key="files.trimTrailingWhitespace", value="true", scope="workspace")
    data = json.loads(ws.read_text())
    assert data["settings"] == {"files.trimTrailingWhitespace": True}
    assert data["folders"] == [{"path": "project"}]


def test_keybindings_like_osworld_930fdb3b_and_ea98c5d7(home):
    kb = home / ".config" / "Code" / "User" / "keybindings.json"
    ok("vscode.set_keybinding", action="add", key="ctrl+j", command="workbench.action.focusActiveEditorGroup",
       when="terminalFocus")
    ok("vscode.set_keybinding", action="remove", key="ctrl+f", command="list.find",
       when="listFocus && listSupportsFind")
    data = json.loads(kb.read_text())
    assert {"key": "ctrl+j", "command": "workbench.action.focusActiveEditorGroup", "when": "terminalFocus"} in data
    assert {"key": "ctrl+f", "command": "-list.find", "when": "listFocus && listSupportsFind"} in data
    r = ok("vscode.set_keybinding", action="add", key="ctrl+j", command="workbench.action.focusActiveEditorGroup",
           when="terminalFocus")
    assert r["changed"] is False
    r = ok("vscode.set_keybinding", action="remove", key="ctrl+j", command="workbench.action.focusActiveEditorGroup",
           when="terminalFocus")
    assert r["summary"].startswith("Removed the shortcut ctrl+j") and len(json.loads(kb.read_text())) == 1
    ok("vscode.set_keybinding", action="add", key="ctrl+f", command="list.find",
       when="listFocus && listSupportsFind")
    assert json.loads(kb.read_text()) == [{"key": "ctrl+f", "command": "list.find",
                                           "when": "listFocus && listSupportsFind"}]


# ------------------------------------------------------------------ the bridge protocol, with a fake bridge
class FakeBridge(BaseHTTPRequestHandler):
    docs = {}
    log = []
    folders = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        args = json.loads(self.rfile.read(n) or b"{}")
        name = self.path.strip("/")
        FakeBridge.log.append((name, args))
        if name == "ping":
            res = {"version": "fake", "folders": list(FakeBridge.folders), "workspace_file": None}
        elif name == "doc":
            d = FakeBridge.docs[args["path"]]
            res = {"text": d["text"], "version": d["version"], "dirty": False}
        elif name == "edit":
            d = FakeBridge.docs[args["path"]]
            text = d["text"]
            lines = text.split("\n")

            def off(pos):  # (line, utf16 col) -> offset, as VS Code resolves a Position
                o = sum(len(line) + 1 for line in lines[:pos[0]])
                col16, i, line = 0, 0, lines[pos[0]]
                while col16 < pos[1]:
                    col16 += 2 if ord(line[i]) > 0xFFFF else 1
                    i += 1
                return o + i
            s, e = off(args["start"]), off(args["end"])
            d["text"] = text[:s] + args["text"] + text[e:]
            d["version"] += 1
            res = {"applied": True, "saved": True, "was_dirty": False, "version": d["version"]}
        elif name == "show_edit":
            res = {"shown": True, "was_visible": False}
        else:
            res = {}
        body = json.dumps({"ok": True, "result": res}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def bridge(home):
    srv = HTTPServer(("127.0.0.1", 0), FakeBridge)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    reg = home / ".cache" / "cuw" / "vscode_bridge"
    reg.mkdir(parents=True)
    (reg / ("%d.json" % os.getpid())).write_text(json.dumps({"port": srv.server_address[1], "pid": os.getpid(),
                                                              "folders": [str(home)], "focused": True}))
    FakeBridge.docs.clear()
    FakeBridge.log.clear()
    FakeBridge.folders = []
    yield FakeBridge
    srv.shutdown()


@pytest.mark.parametrize("text,args,expect,shown_line", [
    ("a text\nanother text\n", {"action": "replace_text", "find": "text", "replace_with": "test",
                                "all_occurrences": True}, "a test\nanother test\n", 0),
    ("x\r\ny\r\nz\r\n", {"action": "replace_lines", "start_line": 2, "end_line": 2, "text": "Y1\nY2"},
     "x\r\nY1\r\nY2\r\nz\r\n", 1),
    ("\U0001F600 smile\nend\n", {"action": "replace_text", "find": "smile", "replace_with": "grin"},
     "\U0001F600 grin\nend\n", 0),
    ("one\ntwo\n", {"action": "insert_lines", "after_line": 0, "text": "#!/bin/sh"}, "#!/bin/sh\none\ntwo\n", 0),
    ("a\nb\nc\nd\n", {"action": "insert_lines", "after_line": 4, "text": "e"}, "a\nb\nc\nd\ne\n", 4),
    ("a\nb\nc\nd\n", {"action": "insert_lines", "after_line": 2, "text": "x"}, "a\nb\nx\nc\nd\n", 2),
])
def test_edit_through_bridge_matches_compute_edit(home, bridge, text, args, expect, shown_line):
    f = home / "f.txt"
    f.write_text("on disk differs")  # the editor's buffer is what gets edited
    bridge.docs[str(f)] = {"text": text, "version": 1}
    out = call("vscode.edit_file", path=str(f), **args)
    assert out["detail"]["via"] == "editor" and out["receipt"]["saved"] is True
    assert bridge.docs[str(f)]["text"] == expect
    edits = [a for n, a in bridge.log if n == "edit"]
    assert len(edits) == 1 and edits[0]["expect_version"] == 1 and edits[0]["save"] is True
    # the edited file is then shown at the changed line (0-based), as VS Code's own agent edits are
    shows = [a for n, a in bridge.log if n == "show_edit"]
    assert shows == [{"path": str(f), "line": shown_line}] and out["detail"]["shown"] is True


def test_bridge_registry_skips_dead_windows(home, bridge):
    reg = home / ".cache" / "cuw" / "vscode_bridge"
    (reg / "999999.json").write_text(json.dumps({"port": 1, "pid": 999999, "folders": []}))
    wins = vs.bridge_windows()
    assert [w["pid"] for w in wins] == [os.getpid()]
    assert vs.pick_bridge(str(home / "x.py"))["pid"] == os.getpid()


# ------------------------------------------------------------------ geometry helpers
def test_line_height_and_visible_rows():
    assert vs._line_height_px({"font_size": 14, "line_height": 0, "zoom_level": 0})[0] == 19
    assert vs._line_height_px({"font_size": 14, "line_height": 1.5, "zoom_level": 0})[0] == 21
    assert vs._line_height_px({"font_size": 14, "line_height": 24, "zoom_level": 0})[0] == 24
    assert abs(vs._line_height_px({"font_size": 14, "line_height": 0, "zoom_level": 1})[0] - 22.8) < 1e-6
    rows = vs.visible_rows([[10, 12], [20, 21]])  # lines 13 to 19 folded
    assert rows == {10: 0, 11: 1, 12: 2, 20: 3, 21: 4}


# ------------------------------------------------------------------ the bridge extension package
def test_bridge_vsix_package(home, tmp_path):
    out = vs.build_vsix(vs.BRIDGE_PACKAGE, {"extension.js": vs.BRIDGE_JS.replace("__VERSION__", "0.1.0")},
                        str(tmp_path / "b.vsix"))
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        pkg = json.loads(z.read("extension/package.json"))
        js = z.read("extension/extension.js").decode()
        manifest = z.read("extension.vsixmanifest").decode()
    assert {"[Content_Types].xml", "extension.vsixmanifest", "extension/package.json", "extension/extension.js"} <= names
    assert pkg["publisher"] + "." + pkg["name"] == vs.BRIDGE_ID
    assert pkg["capabilities"]["untrustedWorkspaces"]["supported"] is True
    assert 'Publisher="cuw"' in manifest
    assert "'127.0.0.1'" in js and "0.0.0.0" not in js  # house rule: loopback only
    assert "__VERSION__" not in js


def test_test_vsix_without_publisher_is_undefined_publisher(tmp_path):
    out = vs.build_vsix({"name": "test", "version": "0.0.1", "engines": {"vscode": "^1.60.0"}}, {},
                        str(tmp_path / "test.vsix"))
    with zipfile.ZipFile(out) as z:
        assert 'Publisher="undefined_publisher"' in z.read("extension.vsixmanifest").decode()


def test_registry_and_runner():
    table = vs.register({})
    assert set(table) == set(vs.OPS) and all(k.startswith("vscode.") for k in table)
    assert set(vs.AGENT_TOOLS.values()) <= set(vs.OPS)
    assert set(vs.MUTATING) | set(vs.READ_ONLY) == set(vs.OPS)
    assert json.loads(vs.run('{"op": "vscode.nope"}'))["error"]["code"] == "bad_argument"
    assert set(vs.SPECS) == set(vs.OPS)
    for name, (cls, args, optional, internal, long_running) in vs.SPECS.items():
        assert internal == (name not in vs.AGENT_TOOLS.values())
    assert vs.SPECS["vscode.run_in_terminal"][4] is True


def test_specs_take_every_tool_argument():
    """registry check: a tool may send only arguments its op takes, and must require what the op requires."""
    for mod, app in ((vs, "vscode"), (osd, "os")):
        path = os.path.join(os.path.dirname(APP_OPS), "..", "..", "tools", "apps", app, "agent", "tools.json")
        with open(path) as f:
            tools = json.load(f)["tools"]
        for t in tools:
            cls, args, optional, internal, _ = mod.SPECS[mod.AGENT_TOOLS[t["name"]]]
            assert set(t["parameters"]["properties"]) <= set(args) | set(optional), t["name"]
            assert set(args) <= set(t["parameters"]["required"]), t["name"]


def test_snapshot_without_bridge(home):
    s = home / ".config" / "Code" / "User" / "settings.json"
    s.parent.mkdir(parents=True)
    s.write_text('{"a": 1}')
    ext = home / ".vscode" / "extensions"
    ext.mkdir(parents=True)
    (ext / "extensions.json").write_text(json.dumps([{"identifier": {"id": "Undefined_Publisher.test"},
                                                     "version": "0.0.1"}]))
    r = ok("vscode.snapshot")
    assert r["settings"] == {"a": 1} and r["keybindings"] == []
    assert r["extensions"] == [{"id": "undefined_publisher.test", "version": "0.0.1"}]


VM_ARGV_JSON = """// This configuration file allows you to pass permanent command line arguments to VS Code.
// NOTE: Changing this file requires a restart of VS Code.
{
	// Use software rendering instead of hardware accelerated rendering.
	// "disable-hardware-acceleration": true,

	// Allows to disable crash reporting.
	"enable-crash-reporter": true,

	// Unique id used for correlating crash reports sent from this instance.
	"crash-reporter-id": "ea84c98e-3fc2-4e2a-89fb-5661f5762d54"
}
"""


def test_setup_bridge_turns_on_the_editor_accessibility_tree(home, fake_code):
    # the VM's argv.json (VS Code 1.85.1, cuw), comments and crash-reporter id kept
    argv = home / ".vscode" / "argv.json"
    argv.parent.mkdir(parents=True)
    argv.write_text(VM_ARGV_JSON)
    s = home / ".config" / "Code" / "User" / "settings.json"
    s.parent.mkdir(parents=True)
    s.write_text('{\n  // OSWorld\n  "security.workspace.trust.enabled": false,\n}\n')
    r = ok("vscode.setup_bridge")
    assert r["accessibility"] == {"argv_json": str(argv), "argv_changed": True, "settings_changed": True}
    text = argv.read_text()
    assert "// Allows to disable crash reporting." in text
    data = json.loads(vs.strip_jsonc(text))
    assert data["force-renderer-accessibility"] is True
    assert data["crash-reporter-id"] == "ea84c98e-3fc2-4e2a-89fb-5661f5762d54"
    assert json.loads(s.read_text()) == dict({"security.workspace.trust.enabled": False,
                                              "editor.accessibilitySupport": "off"}, **vs.QUIET_SETTINGS)
    assert any(c[0] == "--install-extension" for c in fake_code)
    r2 = ok("vscode.setup_bridge")  # safe to repeat
    assert r2["accessibility"]["argv_changed"] is False and r2["accessibility"]["settings_changed"] is False
    assert argv.read_text() == text


def test_setup_bridge_quiets_vscode_popups_and_keeps_the_users_own_values(home, fake_code):
    # measured on the VM (1.85.1): the Python recommendation toast and the update badge come by themselves
    assert vs.QUIET_SETTINGS == {"extensions.ignoreRecommendations": True, "update.mode": "none",
                                 "git.openRepositoryInParentFolders": "never"}
    s = home / ".config" / "Code" / "User" / "settings.json"
    s.parent.mkdir(parents=True)
    s.write_text('{"update.mode": "manual", "security.workspace.trust.enabled": false}')
    r = ok("vscode.setup_bridge", accessibility=False)
    assert r["quiet"]["added"] == ["extensions.ignoreRecommendations", "git.openRepositoryInParentFolders"]
    assert r["quiet"]["kept"] == ["update.mode"]
    data = json.loads(s.read_text())
    assert data["update.mode"] == "manual" and data["extensions.ignoreRecommendations"] is True
    assert data["security.workspace.trust.enabled"] is False
    r = ok("vscode.setup_bridge", accessibility=False)  # safe to repeat
    assert r["quiet"]["added"] == []
    s.write_text("{}")
    assert ok("vscode.setup_bridge", accessibility=False, quiet=False)["quiet"] is None
    assert json.loads(s.read_text()) == {}


def test_setup_bridge_writes_argv_json_when_missing_and_can_skip(home, fake_code):
    r = ok("vscode.setup_bridge")
    assert json.loads((home / ".vscode" / "argv.json").read_text()) == {"force-renderer-accessibility": True}
    assert r["accessibility"]["argv_changed"] is True
    r = ok("vscode.setup_bridge", accessibility=False)
    assert r["accessibility"] is None


# ------------------------------------------------------------------ VS Code's own idea of having the focus
def _focus_fakes(monkeypatch, states):
    """xdotool says VS Code (0x800003) is active; the bridge's window.state.focused answers from `states`."""
    calls = []

    def sh(argv, timeout=10.0, check=False, input_text=None, env=None):
        calls.append(list(argv))
        if argv[:2] == ["xdotool", "getactivewindow"]:
            return 0, "%d\n" % 0x800003, ""
        return 0, "", ""
    monkeypatch.setattr(osd, "sh", sh)
    monkeypatch.setattr(vs.time, "sleep", lambda s: None)
    monkeypatch.setattr(osd, "x11_windows", lambda: [
        {"id": "0x02000003", "wm_class": "gjs.Gjs", "pid": 3, "desktop": -1, "title": "@!0,0;BDHF"},
        {"id": "0x0300000a", "wm_class": "gnome-terminal-server.Gnome-terminal", "pid": 5, "desktop": 0,
         "title": "user@user-virtual-machine: ~"},
        {"id": "0x00800003", "wm_class": "code.Code", "pid": 77, "desktop": 0, "title": "food.py - snake"}])
    monkeypatch.setattr(vs, "bridge_windows", lambda: [{"pid": 77, "port": 1}])
    seq = list(states)
    monkeypatch.setattr(vs, "bridge_call", lambda info, name, args=None, timeout=10.0:
                        {"focused": seq.pop(0) if len(seq) > 1 else seq[0]})
    return calls


def test_ensure_focused_moves_the_focus_away_and_back_when_vscode_missed_it(monkeypatch):
    calls = _focus_fakes(monkeypatch, [False, False, True])
    r = vs.ensure_focused()
    assert r == {"focused": True, "fixed": 2}
    moves = [c for c in calls if c[0] == "xdotool" and c[1] in ("windowfocus", "windowactivate")]
    assert moves == [["xdotool", "windowfocus", "--sync", str(0x02000003)],
                     ["xdotool", "windowactivate", "--sync", str(0x800003)]] * 2  # never raises another window


def test_ensure_focused_does_nothing_when_vscode_has_the_focus_or_is_not_in_front(monkeypatch):
    calls = _focus_fakes(monkeypatch, [True])
    assert vs.ensure_focused() == {"focused": True, "fixed": 0}
    assert not [c for c in calls if c[1:2] == ["windowfocus"]]
    assert vs.ensure_focused(win_id="0x0300000a")["reason"] == "not the active window"
    calls = _focus_fakes(monkeypatch, [False])
    assert vs.ensure_focused(tries=2) == {"focused": False, "fixed": 2}
    out = json.loads(vs.run({"op": "vscode.ensure_focused", "args": {"tries": 1}}))
    assert out["status"] == "ok" and "background" in out["receipt"]["summary"]
    assert osd.FOCUS_FIXERS["code.Code"]  # registered for os_desktop.fix_focus (after typing, focus_window)


def test_bridge_of_window_pid_walks_up_from_the_extension_host(monkeypatch):
    # the bridge runs in the extension host (pid 300), a child of VS Code's main process (100), whose pid the X
    # window carries; a second window's host (400) belongs to main process 200
    monkeypatch.setattr(vs, "bridge_windows", lambda: [{"pid": 300, "port": 1}, {"pid": 400, "port": 2}])
    parents = {300: 150, 150: 100, 100: 1, 400: 200, 200: 1}
    monkeypatch.setattr(osd, "_proc_stat", lambda pid: {"ppid": parents.get(pid, 1)})
    assert vs.bridge_of_window_pid(100)["port"] == 1 and vs.bridge_of_window_pid(200)["port"] == 2
    assert vs.bridge_of_window_pid(999) is None  # two bridges, neither under that process
    monkeypatch.setattr(vs, "bridge_windows", lambda: [{"pid": 300, "port": 1}])
    assert vs.bridge_of_window_pid(999)["port"] == 1  # a single window: its bridge


# ------------------------------------------------------------------ loop 2: D0 guard, command ids, ending the poll
def test_run_in_terminal_refuses_gui_input(home, monkeypatch):
    """refused before VS Code is looked for, with the marker the records keep."""
    monkeypatch.setattr(vs, "bridge_or_none", lambda: (_ for _ in ()).throw(AssertionError("not reached")))
    out = call("vscode.run_in_terminal", command="xdotool search --name Code windowactivate")
    assert out["status"] == "error" and out["error"]["code"] == "bad_argument"
    assert out["error"]["message"].startswith(osd.GUI_INPUT_MARK)


def test_command_status_of_an_integration_id_ends_when_the_program_waits(monkeypatch):
    """A vsx id carries the terminal's shell pid, so a program waiting for keys ends the poll at once."""
    monkeypatch.setattr(vs, "bridge_windows", lambda: [{"pid": 41, "port": 1, "token": "t"}])
    monkeypatch.setattr(vs, "bridge_call", lambda info, name, args=None, timeout=10.0: {"state": "running"})
    monkeypatch.setattr(osd, "_proc_tty", lambda pid: "/dev/pts/9")
    monkeypatch.setattr(osd, "program_state",
                        lambda pid, tty, settle_s=0.3: {"state": "waiting_for_input", "why": "echo off"}
                        if (pid, tty) == (77, "/dev/pts/9") else None)
    r = ok("vscode.command_status", command_id="vsx:41:3:77")
    assert r["state"] == "completed" and r["command_state"] == "waiting_for_input"
    r = ok("vscode.command_status", command_id="vsx:41:3")  # an id from before loop 2: no shell pid
    assert r["state"] == "running"
    out = call("vscode.command_status", command_id="vsx:41")
    assert out["status"] == "error" and out["error"]["code"] == "bad_argument"


def test_terminal_receipt_ends_for_a_program_in_its_own_window(monkeypatch):
    monkeypatch.setattr(osd, "program_state", lambda pid, tty, settle_s=0.3: {"state": "window", "title": "Snake"})
    r = vs._terminal_receipt("Ran", False, None, "pts_1@4", 100.0, 55, "/dev/pts/1")
    assert r["state"] == "completed" and r["command_state"] == "window" and "_detail" in r
    assert r["summary"] == "Ran the command in the VS Code terminal. It is still running in a window it opened."
    monkeypatch.setattr(osd, "program_state", lambda pid, tty, settle_s=0.3: None)
    r = vs._terminal_receipt("Ran", False, None, "pts_1@4", 100.0, 55, "/dev/pts/1")
    assert r["state"] == "running" and r["_detail"]["poll"]["op"] == "vscode.command_status"


# ------------------------------------------------------------------ loop 3: D0 in files, one bit, no side channels
def test_file_tools_refuse_text_that_names_a_gui_input_program(home):
    """a script written with the file tools, then run, was the way around the terminal guard."""
    out = call("vscode.create_file", path="~/project/click.py", text="from Xlib.ext.xtest import fake_input\n")
    assert out["status"] == "error" and out["error"]["message"].startswith(osd.GUI_INPUT_MARK)
    assert not (home / "project" / "click.py").exists()
    (home / "project" / "a.py").write_text("print(1)\n")
    out = call("vscode.edit_file", path="~/project/a.py", action="insert_lines", after_line=1,
               text="import pyautogui\n")
    assert out["status"] == "error" and out["error"]["message"].startswith(osd.GUI_INPUT_MARK)
    assert (home / "project" / "a.py").read_text() == "print(1)\n"
    assert call("vscode.create_file", path="~/project/ok.py", text="print('pyautogui.txt')\n")["status"] == "ok"


def test_edit_errors_and_receipts_carry_no_line_counts_or_match_counts(home):
    """the file's length and how often a text appears are for the screen to show."""
    t = "one\ntwo\nthree\n"
    with pytest.raises(vs.AppOpError) as e:
        vs.compute_edit(t, {"action": "replace_lines", "start_line": 2, "end_line": 9, "text": "x"})
    assert e.value.message == "lines 2 to 9 are not all in the file" and e.value.extra["detail"] == {"lines": 3}
    with pytest.raises(vs.AppOpError) as e:
        vs.compute_edit(t, {"action": "insert_lines", "after_line": 7, "text": "x"})
    assert "3" not in e.value.message
    (home / "project" / "w.txt").write_text("a b a b a\n")
    r = ok("vscode.edit_file", path="~/project/w.txt", action="replace_text", find="a", replace_with="c",
           all_occurrences=True)
    assert r["summary"] == "Replaced every occurrence in w.txt and saved it." and "3" not in r["summary"]


def test_terminal_receipts_are_one_bit(monkeypatch):
    """the VS Code terminal says succeeded or failed; the exit status goes to the records."""
    r = vs._terminal_receipt("Ran", False, {"exit": 14}, "pts_1@4", 100.0, 55, "/dev/pts/1")
    assert r["command_state"] == "failed" and "14" not in json.dumps({k: v for k, v in r.items() if k != "_detail"})
    assert r["_detail"]["exit_status"] == 14
    monkeypatch.setattr(vs, "bridge_windows", lambda: [{"pid": 41, "port": 1}])
    monkeypatch.setattr(vs, "bridge_call", lambda info, name, args=None, timeout=10.0:
                        {"state": "completed", "exit_code": 0})
    out = call("vscode.command_status", command_id="vsx:41:3:77")
    assert out["receipt"] == {"state": "completed", "command_state": "succeeded", "id": "vsx:41:3:77",
                              "summary": "It finished and succeeded."}
    assert out["detail"] == {"exit_status": 0}


def test_code_cli_failures_keep_its_words_for_the_records(home, monkeypatch):
    monkeypatch.setattr(vs, "bridge_or_none", lambda path=None: None)
    monkeypatch.setattr(vs, "run_code", lambda args, timeout=20.0: (1, "", "secret words from code"))
    (home / "project" / "a.py").write_text("x\n")
    out = call("vscode.open", path="~/project/a.py", line=3)
    assert out["error"]["message"] == "VS Code's code command failed" and "secret" in json.dumps(out["error_detail"])
    monkeypatch.setattr(vs, "run_code", lambda args, timeout=20.0: (1, "", "Failed Installing Extensions: secret"))
    (home / "Desktop" / "x.vsix").write_bytes(b"PK")
    out = call("vscode.install_extension", vsix_path="~/Desktop/x.vsix")
    assert out["error"]["message"] == "the extension did not install: VS Code refused it"


# ------------------------------------------------------------------ fix relative paths, a line typed into a running program
def test_a_relative_path_is_taken_from_the_folder_open_in_vscode(home, bridge):
    """ide_multi_1: main.py went to ~/main.py while ~/Desktop/snake was open; VS Code's terminal takes it from the
 open folder, so the file tools do too, and a missing file's error names that folder."""
    snake = home / "Desktop" / "snake"
    snake.mkdir()
    (snake / "main.py").write_text("print(1)\n")
    (home / "main.py").write_text("decoy\n")
    bridge.folders = [str(snake)]
    bridge.docs[str(snake / "main.py")] = {"text": "print(1)\n", "version": 1}
    ok("vscode.open", path="main.py", line=1)
    assert [a["path"] for n, a in bridge.log if n == "open"] == [str(snake / "main.py")]
    ok("vscode.edit_file", path="main.py", action="replace_text", find="1", replace_with="2")
    assert bridge.docs[str(snake / "main.py")]["text"] == "print(2)\n"
    assert (home / "main.py").read_text() == "decoy\n"
    ok("vscode.create_file", path="lib/util.py", text="x = 1\n")
    assert (snake / "lib" / "util.py").read_text() == "x = 1\n"
    ok("vscode.rename_file", path="lib/util.py", new_name="tools/util.py")
    assert (snake / "tools" / "util.py").exists() and not (home / "tools").exists()
    out = call("vscode.open", path="nope.py")
    assert out["error"]["code"] == "not_found"
    assert out["error"]["message"] == "nope.py does not exist in ~/Desktop/snake, the folder open in VS Code"
    out = call("vscode.edit_file", path="nope.py", action="replace_text", find="a", replace_with="b")
    assert out["error"]["message"] == "nope.py does not exist in ~/Desktop/snake, the folder open in VS Code"
    # several folders: the first that has it
    (home / "project" / "only_here.py").write_text("y\n")
    bridge.folders = [str(snake), str(home / "project")]
    bridge.log.clear()
    ok("vscode.open", path="only_here.py")
    assert [a["path"] for n, a in bridge.log if n == "open"] == [str(home / "project" / "only_here.py")]
    out = call("vscode.open", path="nope.py")
    assert out["error"]["message"] == "nope.py does not exist in ~/Desktop/snake or ~/project, the folders open in VS Code"
    # ~ and / paths are not affected
    bridge.log.clear()
    ok("vscode.open", path="~/main.py")
    assert [a["path"] for n, a in bridge.log if n == "open"] == [str(home / "main.py")]


def test_a_relative_path_is_taken_from_home_when_no_folder_is_open(home, bridge):
    (home / "main.py").write_text("x\n")
    bridge.folders = []
    ok("vscode.open", path="main.py")
    assert [a["path"] for n, a in bridge.log if n == "open"] == [str(home / "main.py")]
    out = call("vscode.open", path="nope.py")
    assert out["error"]["message"] == "nope.py does not exist in the home folder; no folder is open in VS Code"


def test_without_the_bridge_the_open_folder_comes_from_storage_while_its_window_shows_it(home, fake_code,
                                                                                        monkeypatch):
    snake = home / "Desktop" / "snake"
    snake.mkdir()
    (snake / "main.py").write_text("x\n")
    storage = home / ".config" / "Code" / "User" / "globalStorage" / "storage.json"
    storage.parent.mkdir(parents=True)
    storage.write_text(json.dumps({"windowsState": {"lastActiveWindow": {"folder": "file://" + str(snake)}}}))
    monkeypatch.setattr(osd, "x11_windows", lambda: [{"id": "0x1", "title": "main.py - snake - Visual Studio Code"}])
    assert vs.open_folders() == [str(snake)]
    ok("vscode.open", path="main.py")
    assert fake_code[-1] == ["-r", "-g", str(snake / "main.py")]
    # VS Code closed: its record of the last window is stale, so a relative path is taken from home again
    monkeypatch.setattr(osd, "x11_windows", lambda: [])
    assert vs.open_folders() == []
    assert call("vscode.open", path="main.py")["error"]["code"] == "not_found"
    # a workspace file: its folders, relative to the file
    ws = home / "snake.code-workspace"
    ws.write_text('{"folders": [{"path": "Desktop/snake"}]}')
    storage.write_text(json.dumps({"windowsState": {"lastActiveWindow": {
        "workspaceIdentifier": {"configURIPath": "file://" + str(ws)}}}}))
    monkeypatch.setattr(osd, "x11_windows", lambda: [{"id": "0x1",
                                                      "title": "main.py - snake (Workspace) - Visual Studio Code"}])
    assert vs.open_folders() == [str(snake)]


def test_a_line_typed_while_a_program_runs_gets_its_own_id_and_an_honest_receipt(home, monkeypatch):
    """ide_multi_2: the build typed twice during a build was told 'it finished and succeeded' under the running
 build's id. Now it is typed as keys (not through shell integration), gets its own id and says where it went."""
    sent = []

    def fake_call(info, name, args=None, timeout=10.0):
        sent.append((name, args))
        if name == "terminal_prepare":
            return {"pid": 55, "created": False, "shell_integration": True}
        return {"mode": "send_text", "state": "sent"}
    monkeypatch.setattr(vs, "bridge_or_none", lambda path=None: {"pid": 41, "port": 1})
    monkeypatch.setattr(vs, "bridge_call", fake_call)
    monkeypatch.setattr(osd, "shell_busy", lambda pid: pid == 55)
    monkeypatch.setattr(osd, "_proc_tty", lambda pid: "/dev/pts/4")
    monkeypatch.setattr(osd, "wait_prompt", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no wait")))
    out = call("vscode.run_in_terminal", command="npm run build")
    r = out["receipt"]
    assert out["status"] == "ok" and r["state"] == "completed" and r["command_state"] == "typed_into_program"
    assert r["summary"] == ("Typed the line into the program still running in the VS Code terminal; the program "
                            "reads it, or it runs as a new command when the program ends.")
    assert r["id"].startswith("pts_4@t") and osd._CID.match(r["id"])
    assert sent[-1] == ("terminal_run", {"pid": 55, "text": "npm run build", "use_integration": False})
    st = ok("vscode.command_status", command_id=r["id"])
    assert st["state"] == "completed" and st["command_state"] == "typed_into_program" and "finished" not in st["summary"]
