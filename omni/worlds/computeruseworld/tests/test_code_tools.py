# offline tests of the code backend (src/vm/app_ops/code_tools.py): every op with a fake VS Code bridge and real local commands
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

APP_OPS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "vm", "app_ops")
if APP_OPS not in sys.path:
    sys.path.insert(0, APP_OPS)
import code_tools as ct  # noqa: E402
import core  # noqa: E402
import os_desktop as osd  # noqa: E402
import vscode as vs  # noqa: E402


class FakeBridge(BaseHTTPRequestHandler):
    docs = {}
    log = []
    folders = []
    auth = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        args = json.loads(self.rfile.read(n) or b"{}")
        name = self.path.strip("/")
        FakeBridge.log.append((name, args))
        FakeBridge.auth.append(self.headers.get("X-CUW-Auth"))
        if name == "ping":
            res = {"version": "fake", "folders": list(FakeBridge.folders), "workspace_file": None}
        elif name == "state":
            res = {"tabs": [], "folders": list(FakeBridge.folders)}
        elif name == "doc":
            p = args["path"]
            if p not in FakeBridge.docs:
                FakeBridge.docs[p] = {"text": open(p, encoding="utf-8", newline="").read(), "version": 1}
            d = FakeBridge.docs[p]
            res = {"text": d["text"], "version": d["version"], "dirty": False}
        elif name == "edit":
            d = FakeBridge.docs[args["path"]]
            lines = d["text"].split("\n")

            def off(pos):
                return sum(len(x) + 1 for x in lines[:pos[0]]) + pos[1]
            s, e = off(args["start"]), off(args["end"])
            d["text"] = d["text"][:s] + args["text"] + d["text"][e:]
            d["version"] += 1
            with open(args["path"], "w", encoding="utf-8", newline="") as f:  # save
                f.write(d["text"])
            res = {"applied": True, "saved": True, "was_dirty": False, "version": d["version"]}
        else:
            res = {"shown": True}
        body = json.dumps({"ok": True, "result": res}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "home" / "user"
    (h / "proj" / "src").mkdir(parents=True)
    old = vs.HOME
    vs.configure(str(h))
    jobs = tmp_path / "jobs"
    monkeypatch.setattr(core.DEFAULT, "job_dir", str(jobs))
    monkeypatch.setattr(vs, "_storage_last_window", lambda: None)
    yield h
    vs.configure(old)


@pytest.fixture()
def bridge(home):
    srv = HTTPServer(("127.0.0.1", 0), FakeBridge)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    reg = home / ".cache" / "cuw" / "vscode_bridge"
    reg.mkdir(parents=True)
    FakeBridge.docs.clear()
    FakeBridge.log.clear()
    FakeBridge.auth.clear()
    FakeBridge.folders = [str(home / "proj")]
    (reg / ("%d.json" % os.getpid())).write_text(json.dumps({"port": srv.server_address[1], "pid": os.getpid(),
                                                              "folders": [str(home / "proj")], "focused": True}))
    yield FakeBridge
    srv.shutdown()


def call(op, **args):
    return json.loads(ct.run({"op": op, "args": args}))


def ok(op, **args):
    out = call(op, **args)
    assert out["status"] in ("ok", "running"), out
    return out["receipt"], out.get("detail") or {}


def err(op, **args):
    out = call(op, **args)
    assert out["status"] == "error", out
    return out["error"]["reason"], out["error"]["message"]


def names(bridge):
    return [n for n, _ in bridge.log]


# ------------------------------------------------------------------ read
def test_read_numbered_lines_and_reveal(home, bridge):
    (home / "proj" / "app.py").write_text("".join("line %d\n" % i for i in range(1, 11)))
    r, d = ok("code.read_file", path="app.py", start_line=3, line_count=4)
    assert d["output"].splitlines() == ["     3\tline 3", "     4\tline 4", "     5\tline 5", "     6\tline 6"]
    assert r["summary"] == "Read lines 3 to 6 of 10 of app.py; the file goes on after line 6."
    assert "output" not in r and d["shown"] is True
    reveal = [a for n, a in bridge.log if n == "reveal"][-1]
    assert reveal == {"path": str(home / "proj" / "app.py"), "start": 3, "end": 6}


def test_read_caps_lines_and_cuts_long_lines(home, bridge):
    (home / "proj" / "big.txt").write_text("".join(("x" * 50) + "\n" for _ in range(900)))
    r, d = ok("code.read_file", path="big.txt", line_count=5000)
    assert len(d["output"].splitlines()) == 600 and "at most 600 lines" in r["summary"]
    r, d = ok("code.read_file", path="big.txt", limits={"read_lines": 2, "read_line_chars": 10})
    assert d["output"].splitlines() == ["     1\t" + "x" * 10 + " [line cut at 10 characters]"] * 1 + \
        ["     2\t" + "x" * 10 + " [line cut at 10 characters]"]


def test_read_binary_empty_folder_and_missing(home, bridge):
    (home / "proj" / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 3000)
    r, d = ok("code.read_file", path="chart.png")
    assert d["output"] == "binary file: image/png, 2.9 KB" and d["binary"]
    assert [a for n, a in bridge.log if n == "reveal"][-1]["binary"] is True
    (home / "proj" / "empty.txt").write_text("")
    assert ok("code.read_file", path="empty.txt")[0]["summary"] == "empty.txt is empty."
    assert err("code.read_file", path="src")[0] == "bad_argument"
    assert err("code.read_file", path="nope.py")[0] == "not_found"
    (home / "proj" / "a.txt").write_text("a\n")
    assert err("code.read_file", path="a.txt", start_line=5)[0] == "bad_argument"


def test_relative_path_goes_to_home_without_a_folder(home):
    (home / "notes.txt").write_text("hi\n")
    r, d = ok("code.read_file", path="notes.txt")
    assert d["output"] == "     1\thi" and d["shown"] is False


# ------------------------------------------------------------------ write and edit
def test_write_creates_refuses_and_overwrites(home, bridge):
    r, d = ok("code.write_file", path="src/new/mod.py", text="a = 1\nb = 2\n")
    assert (home / "proj" / "src" / "new" / "mod.py").read_text() == "a = 1\nb = 2\n"
    assert r["summary"] == "Wrote src/new/mod.py, 2 lines." and d["created"] and d["via"] == "disk"
    assert err("code.write_file", path="src/new/mod.py", text="x")[0] == "exists"
    r, d = ok("code.write_file", path="src/new/mod.py", text="a = 3\n", overwrite=True)
    assert (home / "proj" / "src" / "new" / "mod.py").read_text() == "a = 3\n" and d["via"] == "editor"
    assert r["summary"].startswith("Replaced src/new/mod.py")
    reason, msg = err("code.write_file", path="x.sh", text="xdotool key ctrl+s")
    assert reason == "bad_argument" and msg.startswith("not allowed: GUI input")


def test_edit_through_the_editor_when_the_folder_is_open(home, bridge):
    f = home / "proj" / "app.py"
    f.write_text("def f():\n    return 1\n\nx = f()\n")
    r, d = ok("code.edit_file", path="app.py", old_text="    return 1", new_text="    return 2")
    assert f.read_text() == "def f():\n    return 2\n\nx = f()\n"
    assert d["via"] == "editor" and d["line"] == 2 and "edit" in names(bridge) and "show_edit" in names(bridge)
    assert r["summary"] == "Replaced the text at line 2 of app.py and saved it."


def test_edit_on_disk_outside_the_folder_and_errors(home, bridge):
    f = home / "other.txt"
    f.write_text("a b a\r\nb\r\n")
    r, d = ok("code.edit_file", path="~/other.txt", old_text="b\n", new_text="c\n")
    assert f.read_bytes() == b"a b a\r\nc\r\n" and d["via"] == "disk"
    assert err("code.edit_file", path="~/other.txt", old_text="zzz", new_text="y")[0] == "not_found"
    reason, msg = err("code.edit_file", path="~/other.txt", old_text="a", new_text="y")
    assert reason == "ambiguous" and "2 times" in msg
    r, d = ok("code.edit_file", path="~/other.txt", old_text="a", new_text="y", replace_all=True)
    assert f.read_bytes() == b"y b y\r\nc\r\n" and d["replaced"] == 2
    assert err("code.edit_file", path="~/other.txt", old_text="y", new_text="y")[0] == "bad_argument"


# ------------------------------------------------------------------ search and list
def test_search_matches_context_include_and_ignored(home, bridge):
    p = home / "proj"
    (p / "src" / "a.py").write_text("import os\n# TODO one\nx = 1\n")
    (p / "src" / "b.txt").write_text("todo two\n")
    (p / "node_modules").mkdir()
    (p / "node_modules" / "c.py").write_text("TODO hidden\n")
    r, d = ok("code.search", pattern="todo", ignore_case=True)
    assert d["output"].splitlines() == ["src/a.py:2: # TODO one", "src/b.txt:1: todo two"]
    assert r["summary"] == "2 matching lines in 2 files in the open folder."
    r, d = ok("code.search", pattern="TODO", include="*.py", context_lines=1)
    assert d["output"].splitlines() == ["src/a.py-1- import os", "src/a.py:2: # TODO one", "src/a.py-3- x = 1"]
    assert ok("code.search", pattern="nothing here")[0]["summary"].startswith("No line matches")
    assert err("code.search", pattern="(")[0] == "bad_argument"
    assert any(n == "term" and a["action"] == "write" for n, a in bridge.log)


def test_search_stops_at_the_cap(home, bridge):
    (home / "proj" / "many.txt").write_text("hit\n" * 50)
    r, d = ok("code.search", pattern="hit", limits={"search_max_matches": 5})
    assert len(d["output"].splitlines()) == 5 and "stopped at 5 matches" in r["summary"]


def test_list_folder_and_pattern(home, bridge):
    p = home / "proj"
    (p / "src" / "a.py").write_text("x")
    (p / "README.md").write_text("hello")
    (p / ".git").mkdir()
    r, d = ok("code.list_files")
    rows = d["output"].splitlines()
    assert rows[0].startswith("src/  folder") and rows[1].startswith("README.md  5 B")
    assert not any(x.startswith(".git") for x in rows) and r["summary"] == "2 entries in .."
    r, d = ok("code.list_files", pattern="**/*.py")
    assert [x.split()[0] for x in d["output"].splitlines()] == ["src/a.py"]
    r, d = ok("code.list_files", include_ignored=True)
    assert any(x.startswith(".git/") for x in d["output"].splitlines())
    assert err("code.list_files", path="missing")[0] == "not_found"


# ------------------------------------------------------------------ run and jobs
def test_run_foreground_output_exit_code_and_mirror(home, bridge):
    r, d = ok("code.run", command="echo out; echo err >&2; exit 3")
    assert d["output"] == "out\nerr\n" and d["exit_code"] == 3
    assert r["summary"].startswith("Ran the command. It exited with code 3 after ")
    term = [a for n, a in bridge.log if n == "term"][0]
    assert term["action"] == "run" and term["command"].startswith("echo out") and term["cwd"] == "~/proj"
    assert d["log"].endswith(".log") and d["log_text"] == "out\nerr\n"


def test_run_cwd_env_and_gui_input_refused(home, bridge):
    r, d = ok("code.run", command="pwd; echo $PAGER $NO_COLOR", cwd="src")
    assert d["output"] == "%s\ncat 1\n" % (home / "proj" / "src")
    assert err("code.run", command="xdotool key a")[1].startswith("not allowed: GUI input")
    assert err("code.run", command="ls", cwd="nowhere")[0] == "not_found"


def test_run_long_output_keeps_head_and_tail(home, bridge):
    r, d = ok("code.run", command="seq 1 5000", limits={"output_max_bytes": 400})
    out = d["output"]
    assert out.startswith("1\n2\n") and out.endswith("4999\n5000\n") and "left out here; the whole output is in" in out
    assert len(out.encode()) - out.count(d["log"]) * len(d["log"].encode()) < 600 and d["log_text"].count("\n") == 5000


def test_run_strips_colour_and_progress(home, bridge):
    r, d = ok("code.run", command=r"printf '\033[31mred\033[0m\n10%%\r50%%\r100%%\n'")
    assert d["output"] == "red\n100%\n"


def test_run_still_running_is_polled_then_timed_out(home, bridge):
    r, d = ok("code.run", command="sleep 30", timeout_s=2, limits={"inline_wait_s": 0.2})
    assert r["state"] == "running" and d["poll"]["op"] == "code.run_status"
    jid = d["poll"]["args"]["id"]
    st = json.loads(ct.run({"op": "code.run_status", "args": {"id": jid}}))["receipt"]
    assert st["state"] == "running"
    deadline = time.time() + 15
    while st["state"] == "running" and time.time() < deadline:
        time.sleep(0.3)
        st = json.loads(ct.run({"op": "code.run_status", "args": dict(d["poll"]["args"])}))["receipt"]
    assert st["state"] == "completed" and st["exit_code"] is None
    assert st["summary"] == "It did not finish within 2 s and was stopped."


def test_run_timeout_is_capped(home, bridge):
    r, d = ok("code.run", command="true", timeout_s=5000)
    assert "(timeout_s is at most 600)" in r["summary"] and d["exit_code"] == 0


def test_background_job_read_wait_stop(home, bridge):
    r, d = ok("code.run", command="echo start; sleep 0.5; echo mid; sleep 30", background=True)
    jid = r["job_id"]
    assert jid.startswith("job-") and r["summary"].endswith("it is running.")
    time.sleep(1.0)
    r, d = ok("code.job", job_id=jid, action="read")
    assert d["output"] == "start\nmid\n" and d["exit_code"] is None and "still running" in r["summary"]
    r, d = ok("code.job", job_id=jid, action="read")
    assert d["output"] == "" and r["summary"].endswith("It printed nothing new.")
    r, d = ok("code.job", job_id=jid, action="wait", wait_s=1, limits={"inline_wait_s": 0.2})
    assert r["state"] == "running" and d["poll"]["args"]["id"] == jid
    r, d = ok("code.job", job_id=jid, action="stop")
    assert r["summary"].startswith("Stopped job %s" % jid)
    snap = json.loads(ct.run({"op": "code.snapshot", "args": {}}))["receipt"]
    assert [j["state"] for j in snap["jobs"] if j["id"] == jid] == ["stopped"]
    assert err("code.job", job_id="job-nothere")[0] == "not_found"
    assert err("code.job", job_id=jid, action="explode")[0] == "bad_argument"


def test_background_that_ends_at_once_says_so(home, bridge):
    r, d = ok("code.run", command="echo done", background=True)
    assert "It exited with code 0" in r["summary"] and d["output"] == "done\n" and d["exit_code"] == 0


def test_wait_returns_at_the_end(home, bridge):
    r, _ = ok("code.run", command="sleep 1.5; echo fin", background=True)
    r, d = ok("code.job", job_id=r["job_id"], action="wait", wait_s=5)
    assert d["output"] == "fin\n" and d["exit_code"] == 0 and "ended" in r["summary"]


# ------------------------------------------------------------------ the dispatcher: auth, table, limits
def test_bridge_calls_carry_the_requests_auth(home, bridge, tmp_path):
    (home / "proj" / "a.py").write_text("x\n")
    d = core.Dispatcher(autoload=False, lock_path=str(tmp_path / "lock"), job_dir=str(tmp_path / "jobs"))
    osd.register_with_core(ct.SPECS, ct.OPS, core=type("C", (), {"op": staticmethod(d.op)}))
    tok = "t" * 24
    rep = d.handle({"op": "code.read_file", "args": {"path": "a.py"}, "auth": tok})
    assert rep["ok"], rep
    assert tok in FakeBridge.auth and core.current_auth() is None and tok not in json.dumps(rep)
    assert d.handle({"op": "code.read_file", "args": {"path": "a.py"}, "auth": "short"})["error"]["code"] == \
        "bad_request"


def test_specs_match_the_tools_file(world_root):
    tools = json.loads((world_root / "tools/apps/code/agent/tools.json").read_text())["tools"]
    assert [t["name"] for t in tools] == list(ct.AGENT_TOOLS)
    for t in tools:
        cls, req, opt, internal, _ = ct.SPECS[ct.AGENT_TOOLS[t["name"]]]
        assert not internal and set(t["parameters"]["required"]) >= set(req)
        assert set(t["parameters"]["properties"]) <= set(req) | set(opt) - {"limits"}


def test_world_limits_match_the_defaults(world_root):
    from computeruseworld.apps import registry as reg

    assert reg.ide_limits(world_root) == ct.IDE_LIMITS
    args = reg.bridge_args({"apps": ["code", "vscode"]}, world_root)
    assert args["code_run"] == {"limits": ct.IDE_LIMITS} and "code_run" not in reg.bridge_args(
        {"apps": ["vscode"]}, world_root)
    assert ct.limits({"limits": {"read_lines": 5}})["read_lines"] == 5
    with pytest.raises(osd.AppOpError):
        ct.limits({"limits": {"nope": 1}})


def test_keep_head_and_tail_and_clean():
    text = "".join("%d\n" % i for i in range(1000))
    out, cut = ct.keep_head_and_tail(text, 200, "/tmp/x.log")
    assert cut and out.startswith("0\n") and out.endswith("999\n") and "/tmp/x.log" in out
    assert ct.keep_head_and_tail("short", 200) == ("short", False)
    assert ct.clean_output(b"\x1b[1mbold\x1b[0m\r\nok\n") == "bold\nok\n"


# ------------------------------------------------------------------ not_found names where a relative path was looked for
def test_a_relative_path_not_found_names_the_folder_open_in_vscode(home, bridge):
    """Worded as the vscode tools word it (vscode._missing), two-app AV drop: os_code_t10 av91 got only
 "data does not exist" from code_list_files and never learned where the project is. Absolute and ~ paths keep the
 plain wording; nothing suggests what to do."""
    for op, args in (("code.list_files", {"path": "data"}), ("code.read_file", {"path": "data/x.csv"}),
                     ("code.search", {"pattern": "x", "path": "data"}),
                     ("code.edit_file", {"path": "data/x.csv", "old_text": "a", "new_text": "b"})):
        reason, msg = err(op, **args)
        assert reason == "not_found" and msg == "%s does not exist in ~/proj, the folder open in VS Code" % args["path"]
    reason, msg = err("code.run", command="ls", cwd="data")
    assert msg == "the folder data does not exist in ~/proj, the folder open in VS Code"
    msg = err("code.read_file", path="~/proj/nope.py")[1]
    assert msg.endswith("nope.py does not exist") and "open in VS Code" not in msg
