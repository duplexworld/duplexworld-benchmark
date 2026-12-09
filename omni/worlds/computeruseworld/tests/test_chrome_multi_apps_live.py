# the owner replay of the Chrome part of OSWorld's solvable multi_apps tasks, scored by OSWorld's Chrome checkers
"""The four OSWorld multi_apps tasks that data/apps/coverage_chrome.json marks solvable, Chrome part only (opt in).

Plain words: these tasks mix Chrome with the terminal, Thunderbird or Calc. container has only Chrome, so each
test builds the Chrome side of the task's start as OSWorld does (live pages replaced by local stand-ins, D5), runs
the Chrome steps of the oracle through core.py, and scores them with OSWorld's own Chrome getter and metric. The other
apps' steps are their owners' (the owner calc_save thunderbird_show os_run_command) and are not run here; where a
task's check also has a non-Chrome part (48c46dc7's window list, e135df7c's HTML compare), only the Chrome part is
scored, and the result says so (scope chrome_part).

Run: CUW_B04_LIVE=1 [CUW_B04_CHROME=cft130] pytest tests/test_chrome_multi_apps_live.py
Scores land in var/cuw/b04/results/multi_apps_live_<variant>.json.
"""
import json
import time
from pathlib import Path

import pytest

from test_chrome_kit import COVERAGE_FILE, LIVE, OSWORLD, Box, docker_ready, osworld, stand_in_page
from test_chrome_osworld_live import CACHE, RESULTS, STAND_IN_ROOT, mapped

pytestmark = [pytest.mark.skipif(not LIVE, reason="live Chrome tests: set CUW_B04_LIVE=1"),
              pytest.mark.skipif(LIVE and not docker_ready(), reason="the B04 Chrome image is not available")]

MULTI = OSWORLD / "evaluation_examples" / "examples" / "multi_apps"
# the live pages these tasks open, as local stand-ins with the same titles (served by the kit's site on 127.0.0.1)
STAND_INS = {
    "https://github.com": ("osworld/github.html", "GitHub: Let's build from here"),
    "https://docs.python.org/3/": ("osworld/python_docs.html", "3.13.0 Documentation"),
    "https://www.apple.com/": ("osworld/apple.html", "Apple"),
    "https://scholar.google.com/": ("osworld/scholar.html", "Google Scholar"),
    "https://www.amazon.com/": ("osworld/amazon.html", "Amazon.com. Spend less. Smile more."),
    "https://aclanthology.org/": ("osworld/acl.html", "ACL Anthology"),
    "https://openai.com/": ("osworld/openai.html", "OpenAI"),
    "https://www.linkedin.com/home/": ("osworld/linkedin.html", "LinkedIn: Log In or Sign Up"),
}
UMAP = dict((url, STAND_IN_ROOT + path) for url, (path, _t) in STAND_INS.items())
COV = dict((t["id"], t) for t in json.loads(COVERAGE_FILE.read_text())["tasks"] if t.get("domain") == "multi_apps")


@pytest.fixture(scope="module")
def box():
    b = Box().ensure()
    for path, title in STAND_INS.values():
        b.write("/tmp/b04site/" + path, stand_in_page(title).encode())
    yield b
    b.stop_chrome()


def spec(prefix):
    path = next(MULTI.glob(prefix + "*.json"))
    return json.loads(path.read_text())


def chrome_steps(task_id):
    return [s for s in COV[task_id]["oracle"] if s["tool"].startswith("chrome_")]


def run_chrome_oracle(box, task_id):
    receipts = []
    for step in mapped(chrome_steps(task_id), UMAP):
        reply = box.tool(step)
        assert reply["ok"], (step, reply["error"])
        receipts.append(reply["receipt"])
    return receipts


def score(box, evaluator, tmp_path, settle_s=0.0):
    deadline = time.time() + settle_s
    while True:
        out = osworld({"kind": "evaluate", "evaluator": evaluator}, tmp_path)
        assert out["ok"], out
        if out["score"] >= 1.0 or time.time() >= deadline:
            return out
        time.sleep(2)


def record(task_id, box, out, receipts, scope):
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / ("multi_apps_live_%s.json" % box.variant)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    data[task_id] = {"score": out["score"], "parts": out["parts"], "receipts": receipts, "scope": scope,
                     "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    path.write_text(json.dumps(data, indent=1, sort_keys=True))


def test_48c46dc7_open_two_pages_when_chrome_has_no_window(box, tmp_path):
    """Chrome runs with --no-startup-window, as OSWorld starts it here: the first address opens a window."""
    s = spec("48c46dc7")
    box.fresh_profile()
    box.start_chrome(flags="--no-startup-window")
    receipts = run_chrome_oracle(box, s["id"])
    ev = s["evaluator"]
    chrome_part = {"func": "is_expected_tabs", "result": ev["result"][1], "expected": mapped(ev["expected"][1], UMAP)}
    out = score(box, chrome_part, tmp_path)
    record(s["id"], box, out, receipts, "chrome_part")
    assert out["score"] == 1.0, out


def test_58565672_open_the_emails_link_in_a_new_tab(box, tmp_path):
    s = spec("58565672")
    box.fresh_profile()
    box.start_chrome()
    out = osworld({"kind": "open_tabs", "urls": mapped(s["config"][2]["parameters"]["urls_to_open"], UMAP)}, tmp_path)
    assert out["ok"], out
    time.sleep(1.0)
    receipts = run_chrome_oracle(box, s["id"])
    out = score(box, mapped(s["evaluator"], UMAP), tmp_path)  # the whole check reads only Chrome's tabs
    record(s["id"], box, out, receipts, "whole_check")
    assert out["score"] == 1.0, out


def test_a74b607e_load_the_unpacked_extension_from_the_desktop(box, tmp_path):
    s = spec("a74b607e")
    box.fresh_profile()
    box.sh("rm -rf /home/user/Desktop/helloExtension /home/user/Desktop/__MACOSX")
    # OSWorld's zip of this task is not cached here; the Chrome domain's helloExtension.zip (6766f2b8) is the same
    # extension folder name, unzipped as the task's config does
    box.write("/home/user/Desktop/helloExtension.zip", (CACHE / "helloExtension.zip").read_bytes())
    box.sh("cd /home/user/Desktop && unzip -q -o helloExtension.zip && rm -f helloExtension.zip")
    box.start_chrome()
    receipts = run_chrome_oracle(box, s["id"])
    out = score(box, s["evaluator"], tmp_path, settle_s=20)  # Chrome writes Preferences within about 10 s
    record(s["id"], box, out, receipts, "whole_check")
    assert out["score"] == 1.0, out


def test_e135df7c_show_the_html_file_in_the_tab_in_front(box, tmp_path):
    s = spec("e135df7c")
    box.fresh_profile()
    box.start_chrome()
    out = osworld({"kind": "open_tabs", "urls": mapped(s["config"][2]["parameters"]["urls_to_open"], UMAP)}, tmp_path)
    assert out["ok"], out
    html = "/home/user/Desktop/annual-enterprise-survey-2021-financial-year-provisional.html"
    box.write(html, b"<!doctype html><html><head><title>annual-enterprise-survey</title></head>"
                    b"<body><table><tr><td>Year</td></tr></table></body></html>\n")  # stands in for Calc's output
    receipts = run_chrome_oracle(box, s["id"])
    ev = s["evaluator"]
    chrome_part = {"func": ev["func"][0], "result": ev["result"][0], "expected": ev["expected"][0]}
    out = score(box, chrome_part, tmp_path)
    record(s["id"], box, out, receipts, "chrome_part")
    assert out["score"] == 1.0, out
