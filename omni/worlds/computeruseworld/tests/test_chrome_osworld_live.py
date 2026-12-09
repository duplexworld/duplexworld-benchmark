# the owner replay of OSWorld's Chrome tasks with the chrome tools, scored by OSWorld's own checkers (opt in)
"""Coverage, measured: each OSWorld Chrome task that data/apps/coverage_chrome.json marks solvable is set up as
OSWorld sets it up, solved by its oracle (chrome tool calls only, through core.py as /run_python runs them in the
VM), and scored by OSWorld's own getter and metric functions, unchanged, from OSWorld's venv.

Plain words: for each task we build the same starting Chrome OSWorld builds, let the tools do the task, then ask
OSWorld's own checker whether it was done. Live web pages are replaced by small local pages with the same titles and
addresses mapped (D5: no live web), and two things differ from a real OSWorld run, both written in the coverage
file per task: the address bar is read over the debugging port (the container has no accessibility tree), and where
OSWorld reads Chrome's files while Chrome runs, the score is taken again for up to `settle_s` seconds, because
Chrome writes Preferences within about 10 s and cookies within 30 s of a change.

Run: CUW_B04_LIVE=1 [CUW_B04_CHROME=cft130|cft124|stable] pytest tests/test_chrome_osworld_live.py
Scores land in var/cuw/b04/results/osworld_live_<variant>.json (one entry per task).
"""
import json
import os
import re
import time
from pathlib import Path

import pytest

from test_chrome_kit import CHROME_VARIANT, COVERAGE_FILE, LIVE, OSWORLD, Box, docker_ready, osworld, stand_in_page

pytestmark = [pytest.mark.skipif(not LIVE, reason="live Chrome tests: set CUW_B04_LIVE=1"),
              pytest.mark.skipif(LIVE and not docker_ready(), reason="the B04 Chrome image is not available")]

TASKS_DIR = OSWORLD / "evaluation_examples" / "examples" / "chrome"
CACHE = Path(os.environ.get("CUW_B04_OSWORLD_CACHE", "var/cuw/b04/osworld"))
RESULTS = Path(os.environ.get("CUW_B04_RESULTS", "var/cuw/b04/results"))
STAND_IN_ROOT = "http://127.0.0.1:8000/"
PROFILE = "/home/user/.config/google-chrome/Default"


def _solvable():
    cov = json.loads(COVERAGE_FILE.read_text())
    return [t for t in cov["tasks"] if t["status"] == "solvable" and t.get("domain", "chrome") == "chrome"]


SOLVABLE = _solvable()


@pytest.fixture(scope="module")
def box():
    b = Box().ensure()
    yield b
    b.stop_chrome()


def url_map(task):
    return dict((s["url"], STAND_IN_ROOT + s["path"]) for s in task.get("live", {}).get("stand_ins", []))


def mapped(obj, umap):
    """The same JSON with every live address replaced by its local stand-in (longest addresses first)."""
    text = json.dumps(obj)
    for live in sorted(umap, key=len, reverse=True):
        text = text.replace(json.dumps(live)[1:-1], json.dumps(umap[live])[1:-1])
    return json.loads(text)


def _jq_merge(part):
    """OSWorld's `jq '. + {...}' Preferences > temp` (a top-level merge) with python3, which the image has."""
    m = re.match(r"^\s*jq\s+'\.\s*\+\s*(\{.*\})'\s+(\S+)\s*>\s*(\S+)\s*$", part)
    if not m:
        raise AssertionError("unexpected jq step: %s" % part)
    obj, src, dst = m.groups()
    code = ("import json, sys; d = json.load(open(sys.argv[2])); d.update(json.loads(sys.argv[1])); "
            "json.dump(d, open(sys.argv[3], 'w'))")
    return "python3 -c %s %s %s %s" % (_sq(code), _sq(obj), _sq(src), _sq(dst))


def _sq(s):
    return "'" + s.replace("'", "'\"'\"'") + "'"


def execute_step(box, command):
    """An OSWorld execute step in the container: package installs (sudo) are dropped, the image has the tools;
 jq merges run as python3; everything else runs as written, as the user."""
    if isinstance(command, list):
        command = " ".join(command)
    parts = [p.strip() for p in command.split("&&")]
    keep = []
    for p in parts:
        if "sudo" in p:
            continue
        keep.append(_jq_merge(p) if p.startswith("jq ") else p)
    if keep:
        box.sh(" && ".join(keep))


def download_step(box, files):
    for f in files:
        name = f["url"].split("?")[0].rstrip("/").split("/")[-1]
        src = CACHE / name
        assert src.is_file(), "OSWorld file %s is not cached in %s" % (name, CACHE)
        box.write(f["path"], src.read_bytes())


def history_step(box, history, cache_dir):
    src = CACHE / "history_empty.sqlite"
    assert src.is_file(), "OSWorld's history_empty.sqlite is not cached in %s" % CACHE
    out = osworld({"kind": "history_db", "history": history, "src": str(src), "dst": str(cache_dir / "History")},
                  cache_dir)
    assert out["ok"], out
    box.sh("rm -f %s/History-journal %s/History-wal" % (PROFILE, PROFILE))
    box.write(PROFILE + "/History", (cache_dir / "History").read_bytes())


def run_steps(box, steps, umap, cache_dir, where):
    for step in steps:
        kind, prm = step["type"], step.get("parameters", {})
        if kind == "launch":
            cmd = prm["command"]
            argv = cmd if isinstance(cmd, list) else cmd.split()
            if argv[0] in ("google-chrome", "chromium"):
                box.start_chrome()
            elif argv[0] == "pkill" and argv[1:] == ["chrome"]:
                box.stop_chrome(how="pkill")
            elif argv[0] == "socat":
                pass  # the bridge runs from the container's start script
            else:
                raise AssertionError("%s: unexpected launch %s" % (where, argv))
        elif kind == "execute":
            execute_step(box, prm["command"])
        elif kind == "chrome_open_tabs":
            out = osworld({"kind": "open_tabs", "urls": mapped(prm["urls_to_open"], umap)}, cache_dir)
            assert out["ok"], out
            time.sleep(1.0)
        elif kind == "chrome_close_tabs":
            out = osworld({"kind": "close_tabs", "urls": mapped(prm["urls_to_close"], umap)}, cache_dir)
            assert out["ok"], out
        elif kind == "chrome_inject_js":
            out = osworld({"kind": "inject_js", "js": prm["js"]}, cache_dir)
            assert out["ok"], out
        elif kind == "update_browse_history":
            history_step(box, prm["history"], cache_dir)
        elif kind == "download":
            download_step(box, prm["files"])
        elif kind == "activate_window":
            box.sh("wmctrl -a Chrome || true")
        elif kind == "sleep":
            time.sleep(float(prm["seconds"]))
        else:
            raise AssertionError("%s: OSWorld step %s is not handled by this replay" % (where, kind))


def cookie_hosts(box):
    code = ("import os, shutil, sqlite3, tempfile\n"
            "p = '%s/Cookies'\n"
            "if not os.path.exists(p): print('')\n"
            "else:\n"
            "    d = tempfile.mkdtemp(); shutil.copy(p, d + '/c')\n"
            "    print(' '.join(sorted(set(r[0] for r in sqlite3.connect(d + '/c').execute('SELECT host_key FROM cookies')))))\n"
            % PROFILE)
    return box.py(code).split()


def record(task, variant, result, kind="osworld_live"):
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / ("%s_%s.json" % (kind, variant))
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    data[task["id"]] = dict(result, at=time.strftime("%Y-%m-%d %H:%M:%S"))
    path.write_text(json.dumps(data, indent=1, sort_keys=True))


@pytest.mark.parametrize("task", SOLVABLE, ids=[t["id"][:8] for t in SOLVABLE])
def test_oracle_passes_osworlds_checker(box, task, tmp_path):
    replay(box, task, task["oracle"], tmp_path, "osworld_live")


GENERIC = [t for t in SOLVABLE if t.get("generic_oracle")]


@pytest.mark.parametrize("task", GENERIC, ids=[t["id"][:8] for t in GENERIC])
def test_generic_oracle_passes_osworlds_checker(box, task, tmp_path):
    """The same settings task done the generic way: open Chrome's settings page and click, choose or
 confirm by the words on it, with no chrome_change_setting call."""
    assert all(step["tool"] != "chrome_change_setting" for step in task["generic_oracle"])
    replay(box, task, task["generic_oracle"], tmp_path, "osworld_generic")


def replay(box, task, oracle, tmp_path, kind):
    spec = json.loads((TASKS_DIR / (task["id"] + ".json")).read_text())
    live = task.get("live", {})
    umap = url_map(task)
    for s in live.get("stand_ins", []):
        box.write("/tmp/b04site/" + s["path"], stand_in_page(s["title"], s.get("body")).encode())
    box.fresh_profile()
    box.sh("rm -rf /home/user/Desktop/* /home/user/Downloads/*")
    run_steps(box, spec.get("config", []), umap, tmp_path, task["id"])
    if not box.chrome_running():
        box.start_chrome()
    if live.get("cookies"):
        out = osworld({"kind": "set_cookies", "cookies": live["cookies"]}, tmp_path)
        assert out["ok"], out
        want = set(c["domain"] for c in live["cookies"])
        deadline = time.time() + 45
        while time.time() < deadline and not want <= set(cookie_hosts(box)):
            time.sleep(2)
        assert want <= set(cookie_hosts(box)), "Chrome did not write the seeded cookies to disk"
    receipts = []
    for step in oracle:
        reply = box.tool(step)
        assert reply["ok"], (step, reply["error"])
        receipts.append(reply["receipt"])
    evaluator = mapped(spec["evaluator"], umap)
    run_steps(box, evaluator.get("postconfig", []), umap, tmp_path, task["id"] + " postconfig")
    deadline = time.time() + float(live.get("settle_s", 0))
    while True:
        out = osworld({"kind": "evaluate", "evaluator": evaluator}, tmp_path)
        assert out["ok"], out
        if out["score"] >= 1.0 or time.time() >= deadline:
            break
        time.sleep(2)
    if live.get("keep_cookie_domain"):
        assert live["keep_cookie_domain"] in cookie_hosts(box), "a cookie of another site was deleted too"
    own = live.get("own_check")
    if own:  # OSWorld's checker is weak here (it passes with no tool call): our own check must pass as well
        deadline, got = time.time() + 20, None
        while time.time() < deadline:
            got = box.op("chrome.snapshot")["receipt"]
            for key in own["snapshot"].split("."):
                got = (got or {}).get(key)
            if got in own["in"]:
                break
            time.sleep(1)
        out["own_check"] = {"got": got, "ok": got in own["in"]}
    record(task, box.variant, {"score": out["score"], "parts": out["parts"], "receipts": receipts,
                               "own_check": out.get("own_check")}, kind)
    assert out["score"] == 1.0, out
    assert not own or out["own_check"]["ok"], out["own_check"]


COUNTERFACTUAL = os.environ.get("CUW_B04_COUNTERFACTUAL") == "1"


@pytest.mark.skipif(not COUNTERFACTUAL, reason="the no-oracle run: set CUW_B04_COUNTERFACTUAL=1 as well")
@pytest.mark.parametrize("task", SOLVABLE, ids=[t["id"][:8] for t in SOLVABLE])
def test_checker_fails_without_the_oracle(box, task, tmp_path):
    """The same setup, postconfig and scoring with no tool call: a checker that still passes is weak (OSWorld's own),
 and the coverage file says so under live.weak_checker."""
    spec = json.loads((TASKS_DIR / (task["id"] + ".json")).read_text())
    live = task.get("live", {})
    umap = url_map(task)
    for s in live.get("stand_ins", []):
        box.write("/tmp/b04site/" + s["path"], stand_in_page(s["title"], s.get("body")).encode())
    box.fresh_profile()
    box.sh("rm -rf /home/user/Desktop/* /home/user/Downloads/*")
    run_steps(box, spec.get("config", []), umap, tmp_path, task["id"])
    if not box.chrome_running():
        box.start_chrome()
    if live.get("cookies"):
        out = osworld({"kind": "set_cookies", "cookies": live["cookies"]}, tmp_path)
        assert out["ok"], out
        want = set(c["domain"] for c in live["cookies"])  # on disk before scoring, as in the oracle run
        deadline = time.time() + 45
        while time.time() < deadline and not want <= set(cookie_hosts(box)):
            time.sleep(2)
        assert want <= set(cookie_hosts(box)), "Chrome did not write the seeded cookies to disk"
    evaluator = mapped(spec["evaluator"], umap)
    run_steps(box, evaluator.get("postconfig", []), umap, tmp_path, task["id"] + " postconfig")
    out = osworld({"kind": "evaluate", "evaluator": evaluator}, tmp_path)
    assert out["ok"], out
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / ("osworld_counterfactual_%s.json" % box.variant)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    data[task["id"]] = {"score": out["score"], "parts": out["parts"], "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    path.write_text(json.dumps(data, indent=1, sort_keys=True))
    if live.get("weak_checker"):
        assert out["score"] == 1.0, "marked weak, but the checker now fails without the oracle: %s" % out
    else:
        assert out["score"] < 1.0, "the checker passes with no tool call; mark the task weak_checker: %s" % out
