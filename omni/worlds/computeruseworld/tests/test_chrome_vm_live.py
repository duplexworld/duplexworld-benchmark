# the owner live test of the Chrome backend on a the owner VM (the shared switch CUW_LIVE_SLOT, tests/conftest.py)
"""The Chrome tools on the real ComputerUseWorld VM, scored by the world's own OSWorld path (opt in).

Plain words: one fresh VM of the current image, the four local sites started by the setup executor and Google Chrome
opened by it the way a scenario opens it. Every site port of ``data/apps/coverage_chrome.json`` is then done with the
agent's tools through /run_python (the agent's path) and checked the way a scenario's ``by: osworld`` part is checked:
OSWorld's own getters run by the world's driver (``scoring/osworld.py``, with the slot's DevTools port) and OSWorld's
metric. The check must fail on the start page, fail with the last step left out, and pass at the end. Also: the
image's Chrome offers to save no address, locate gives a box on the screen, and no receipt quotes the page.

Run: CUW_LIVE_SLOT=<slot> CUW_LIVE_OWNER=b04 pytest tests/test_chrome_vm_live.py (about 4 minutes; nothing billed)
"""
import json
import time
from types import SimpleNamespace

import pytest

from computeruseworld.scoring import osworld as ow
from test_chrome_kit import COVERAGE_FILE

PORTS = json.loads(COVERAGE_FILE.read_text())["site_ports"]["ports"]
SITES = sorted({p["site"] for p in PORTS})
CACHE = "var/tmp/cuw_b04_vm_cache"
PAGE_WORDS = ["Choose your outbound flight", "Tarnwick", "Fernlow Commons", "Quoralis"]  # never in a receipt


@pytest.fixture(scope="module")
def vm(live_session):
    start = {"sites": SITES, "windows": [{"app": "chrome", "open": "http://travel.test/"}], "front": "chrome"}
    live_session.reset(start, apps=["chrome"], scenario_id="b04_chrome_ports")
    return live_session


def state(vm, site, query, post=False):
    out = vm.client.sh_ok("/usr/bin/python3 /opt/cuw/sites/src/sitekit/state_query.py %s '%s'%s"
                          % (site, query, " --post" if post else ""))
    reply = json.loads(out[out.index("{"):])
    assert reply.get("ok"), reply
    return reply["result"]


def osworld_score(vm, ev):
    """The evaluator scored as a scenario's by: osworld part is: getters on the VM, then the metric."""
    funcs, results, expecteds, _opts, many = ow._listify(ev)
    env = dict(ow.vm_ports(SimpleNamespace(base_url=vm.client.base_url)), base_url=vm.client.base_url, cache_dir=CACHE)
    got = ow.run_driver([{"id": str(i), "kind": "getter", "type": g["type"], "config": g, "env": env}
                         for i, g in enumerate(results)])
    values = []
    for i in range(len(results)):
        r = got.get(str(i)) or {"error": "no answer"}
        assert "error" not in r, (ev, r)
        values.append(r["value"])
    job = {"id": "e", "kind": "evaluate", "conj": ev.get("conj", "and"),
           "func": funcs if many else funcs[0], "result": values if many else values[0],
           "expected": [e["rules"] for e in expecteds] if many else expecteds[0]["rules"]}
    out = ow.run_driver([job])["e"]
    assert "error" not in out, out
    scores = [m["score"] for m in out["metrics"]]
    return {"score": 1.0 if all(s == 1.0 for s in scores) else 0.0, "metrics": out["metrics"],
            "got": [repr(v)[:200] for v in values]}


def cart_score(vm, chk):
    lists = [x for x in state(vm, chk["site"], "/lists") if x["name"] == chk["list"]]
    want = dict((i["sku"], i["qty"]) for i in lists[0]["items"]) if lists else None
    got = {}
    for row in state(vm, chk["site"], chk["query"]):
        got[row["sku"]] = got.get(row["sku"], 0) + row["qty"]
    return {"score": 1.0 if want and got == want else 0.0, "got": got, "expected": want}


def score(vm, port):
    return cart_score(vm, port["site_check"]) if port.get("site_check") else osworld_score(vm, port["evaluator"])


def test_chrome_answers_and_offers_to_save_no_address(vm):
    r = vm.op("chrome.ping")
    assert r["ok"], r
    prefs = json.loads(vm.client.sh_ok("cat /home/user/.config/google-chrome/Default/Preferences"))
    assert prefs.get("autofill", {}).get("profile_enabled") is False, prefs.get("autofill")


@pytest.mark.parametrize("port", PORTS, ids=[p["id"].split(":", 1)[1] for p in PORTS])
def test_port_on_the_vm(vm, port):
    state(vm, port["site"], "/reset", post=True)
    assert vm.op("chrome.open_url", {"url": port["start_url"]})["ok"]
    time.sleep(1.0)
    before = score(vm, port)
    half = None
    for k, step in enumerate(port["oracle"]):
        if k == len(port["oracle"]) - 1 and k > 0:
            time.sleep(0.5)
            half = score(vm, port)
        rep = vm.run([step])[0]
        assert rep["ok"], (step, rep.get("error"))
        blob = json.dumps(rep.get("receipt"))
        assert not any(w in blob for w in PAGE_WORDS), blob
    time.sleep(1.0)
    after = score(vm, port)
    assert before["score"] < 1.0, ("passes on the start page", before)
    assert half is None or half["score"] < 1.0, ("passes with the last step left out", half)
    assert after["score"] == 1.0, after


def test_locate_gives_a_box_on_the_screen(vm):
    assert vm.op("chrome.open_url", {"url": "http://travel.test/"})["ok"]
    r = vm.op("chrome.locate", {"anchor": {"text": "Search flights"}})
    assert r["ok"], r
    rec = r["receipt"]
    x, y, w, h = rec["rect"]
    assert rec["visible"] and w > 0 and h > 0 and 0 <= x < 1920 and 0 <= y < 1080, rec


def _front(vm):
    return vm.op("desktop.snapshot", {})["receipt"]["front"]


def test_the_front_column_of_the_notes_is_what_the_vm_does(vm):
    """tools/apps/chrome/notes.yaml front map, measured: with a Files window in front, the calls marked never leave
 it there, and open_url, tab switch, bookmark and change_setting bring Chrome to the front."""
    def other():
        vm.client.sh("wmctrl -l | grep -q ' Documents$' || (setsid nautilus --new-window /home/user/Documents "
                     ">/dev/null 2>&1 &); for i in $(seq 40); do wmctrl -l | grep -q ' Documents$' && break; "
                     "sleep 0.5; done; wmctrl -a Documents; sleep 1")
        f = _front(vm)
        assert f and "google chrome" not in f.lower(), f
        return f
    kept = [{"tool": "chrome_open_url", "args": {"url": "http://travel.test/fare-rules", "new_tab": True}, "raises": True},
            {"tool": "chrome_tab", "args": {"action": "close"}},
            {"tool": "chrome_click", "args": {"target": "Fare rules"}},
            {"tool": "chrome_scroll", "args": {"to": "page_down"}},
            {"tool": "chrome_scroll", "args": {"to": "text", "text": "Airlines"}},
            {"tool": "chrome_tab", "args": {"action": "back"}},
            {"tool": "chrome_tab", "args": {"action": "reload"}},
            {"tool": "chrome_fill_form", "args": {"fields": [{"field": "From", "value": "Seattle (SEA)"}]}},
            {"tool": "chrome_download", "args": {"what": "page_pdf", "folder": "/home/user/Documents"}},
            {"tool": "chrome_open_url", "args": {"url": "http://travel.test/hotels", "new_tab": True}, "raises": True},
            {"tool": "chrome_tab", "args": {"action": "switch", "tab": "Home | Halcyra"}, "raises": True},
            {"tool": "chrome_bookmark", "args": {"action": "add_page"}, "raises": True},
            {"tool": "chrome_change_setting", "args": {"setting": "Font size", "value": "16"}, "raises": True}]
    assert vm.op("chrome.open_url", {"url": "http://travel.test/"})["ok"]
    seen = []
    for call in kept:
        before = other()
        rep = vm.run([{"tool": call["tool"], "args": call["args"]}])[0]
        after = _front(vm)
        seen.append((call["tool"], call["args"], rep.get("ok"), (rep.get("error") or {}).get("message"),
                     after != before, bool(call.get("raises"))))
    vm.client.sh("wmctrl -c Documents || true")
    assert all(s[2] for s in seen), seen
    assert all(s[4] == s[5] for s in seen), [s for s in seen if s[4] != s[5]]
