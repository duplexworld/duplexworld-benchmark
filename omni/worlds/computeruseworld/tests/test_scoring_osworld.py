# by: osworld parts: OSWorld's metrics and getters, unchanged, in its venv; collection end to end
"""OSWorld's own code runs in OSWorld's venv through src/scoring/osworld_driver.py:

- the metrics on local values (compare_text_file, check_include_exclude with a rule, the DesktopEnv list form);
- the whole path on ide_multi_1, as a call would take it: the collector asks a VM for what the checks need, through
 VMClient and OSWorld's own getters (get_vm_file, get_vm_command_line), from a stand-in of OSWorld's VM server
 on 127.0.0.1 (/file and /execute only); then the scorer runs OSWorld's check_python_file_by_test_suite on the
 fetched game files with the scenario's test suite next to them, and check_include_exclude on the git output.

No VM, no network beyond 127.0.0.1, no model."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest
import yaml
from scoring_kit import WORLD, Rec

from computeruseworld.scoring import evaluate as E
from computeruseworld.scoring.osworld import exports, run_driver
from computeruseworld.scoring.state import VMPort, collect, plan

D = WORLD / "data" / "scenarios" / "ide_multi_1"


@pytest.mark.skipif(not __import__("pathlib").Path(__file__).resolve().parents[3].joinpath("var/envs/osworld-calc/bin/python").exists(), reason="needs the osworld-calc environment (SETUP.md section 3)")
def test_the_driver_runs_osworlds_metrics_as_desktopenv_combines_them(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("x = 1\n")
    b.write_text("x = 1\n")
    out = run_driver([
        {"id": "same", "kind": "evaluate", "func": "compare_text_file", "result": str(a), "expected": str(b), "options": {}},
        {"id": "rule", "kind": "evaluate", "func": "check_include_exclude", "result": "FIX_COMMITTED\n",
         "expected": {"include": ["FIX_COMMITTED"], "exclude": []}, "options": {}},
        {"id": "and", "kind": "evaluate", "func": ["exact_match", "check_include_exclude"], "conj": "and",
         "result": ["a", "b"], "expected": None, "options": [{"rules": {"expected": "a"}}, {"rules": {"include": ["c"]}}]},
        {"id": "or", "kind": "evaluate", "func": ["exact_match", "check_include_exclude"], "conj": "or",
         "result": ["a", "b"], "expected": None, "options": [{"rules": {"expected": "a"}}, {"rules": {"include": ["c"]}}]},
        {"id": "none", "kind": "evaluate", "func": "compare_text_file", "result": None, "expected": str(b), "options": {}},
        {"id": "boom", "kind": "evaluate", "func": "compare_text_file", "result": str(tmp_path / "missing"),
         "expected": str(b), "options": {}},
    ])
    assert out["same"]["score"] == 1.0 and out["rule"]["score"] == 1.0
    assert out["and"]["score"] == 0.0 and out["or"]["score"] == 1.0
    assert out["none"]["score"] == 0.0
    assert out["boom"]["score"] == 0.0 and "error" in out["boom"]["metrics"][0]      # a raise is a 0, named
    assert "compare_table" in exports("metrics") and "get_vm_file" in exports("getters")


# ------------------------------------------------------------------ a stand-in of OSWorld's VM server
class FakeVM:
    def __init__(self, files: dict, outputs: list):
        self.files, self.outputs, self.calls = files, outputs, []
        vm = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path == "/file":
                    path = parse_qs(body.decode())["file_path"][0]
                    vm.calls.append(("file", path))
                    if path in vm.files:
                        self.send_response(200)
                        self.end_headers()
                        self.wfile.write(vm.files[path])
                    else:
                        self.send_response(404)
                        self.end_headers()
                    return
                if self.path == "/execute":
                    req = json.loads(body)
                    cmd = json.dumps(req["command"])
                    vm.calls.append(("execute", cmd))
                    out = next((o for k, o in vm.outputs if k in cmd), "")
                    rc = 1 if cmd.startswith('["test", "-e"') else 0
                    data = json.dumps({"status": "success", "output": out, "error": "", "returncode": rc}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(404)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ide_multi():
    return yaml.safe_load((WORLD / "config" / "scenarios" / "ide_multi_1.yaml").read_text())


def _snake_files(fixed: bool) -> dict:
    src = D / "osworld" / "26150609"
    out = {"/home/user/Desktop/snake/%s" % n: (src / n).read_bytes() for n in ("main.py", "settings.py", "snake.py")}
    out["/home/user/Desktop/snake/food.py"] = ((D / "gold" / "food_fixed.py") if fixed else (src / "food.py")).read_bytes()
    return out


GIT = [("printf 'new commit", "new commit 3f2a9c1d | #14 Snake can eat the food now | words:  14 snake can eat the food now "
                             "| files: food.py \n"),                                   # ST2: the commits made during the call
       ("for k in staging production", "on staging 3f2a9c1d | #14 Snake can eat the food now | words:  14 snake can eat the food "
                              "now | files: food.py \n"),                                # ST3: what staging received
       ("git diff --stat", "diff --git a/food.py b/food.py\n"),                          # ST1's diagnostic
       ("repo is synchronous", "snake can eat the food now\nrepo is synchronous\n"),   # ST3's OSWorld diagnostic
       ("IFS= read -r s", "#14 Snake can eat the food now\n"),                       # R1: the newest matching subject
       ("sha256sum", "d0c0c50a54cb333ca9a7434bf53b03b96506c33c04fbc768195151b729170780  -\n")]   # R3


def _call(tmp_path, scen, fixed=True):
    vm = FakeVM(_snake_files(fixed), GIT)
    try:
        from computeruseworld.vm.setup.vmclient import VMClient

        rec = Rec(tmp_path / "rec", scenario_id="ide_multi_1")
        rec.user(1.0, "Hi.").user(4.0, "The snake goes straight through the food, can you fix it?")
        rec.call(8.0, "vscode_edit_file", {"path": "/home/user/Desktop/snake/food.py"})
        rec.user(12.0, "Save the fix in the history with the bug's number from the bug list.")
        rec.call(16.0, "os_run_command", {"command": "cd ~/Desktop/snake && git commit -am '#14 snake can eat the food now'"})
        rec.stop(40.0)
        rec.write()
        root = collect(scen, rec.dir, VMPort(VMClient(vm.url)))
        return rec, root, vm
    finally:
        vm.close()






