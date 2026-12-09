# the owner live replay of OSWorld's live-web Chrome tasks ported to the world's own sites (opt in)
"""OSWorld's live-web Chrome tasks, ported to the local sites, solved with the browsing tools and scored (opt in).

Plain words: OSWorld has 26 Chrome tasks that need the live web (search a flight, filter a shop, open a help page),
which this world never opens (D5). Eleven of them are rewritten for the world's own sites, keeping the kind of
request and OSWorld's own check function: the travel site gets the flight and hotel searches, the supplier gets the
shop filters, the comparison and the cart, the CRM gets a filtered list, the intranet gets the help pages. Each port
is done with the agent's tools (click, fill_form, scroll), then checked the way OSWorld checks the original: the
address or the page text, by OSWorld's own metric function, or, where OSWorld read a cart, the site's own records.
The same check is taken first on the start page with no tool call, and must fail there; for a port of more than one
step it is also taken before the last step, and must fail there too. Every address check also has a condition on the
page the person sees (its innerText, by OSWorld's own getter), so an address the site does not honour fails.

One line: "The browsing tools, not only the settings tool, now pass OSWorld-style checks on our own sites."

Run: CUW_B04_LIVE=1 pytest tests/test_chrome_site_ports_live.py
Scores land in var/cuw/b04/results/site_ports_<variant>.json (one entry per port).
"""
import json
import os
import time
from pathlib import Path

import pytest

from test_chrome_kit import COVERAGE_FILE, LIVE, Box, docker_ready, osworld

pytestmark = [pytest.mark.skipif(not LIVE, reason="live Chrome tests: set CUW_B04_LIVE=1"),
              pytest.mark.skipif(LIVE and not docker_ready(), reason="the B04 Chrome image is not available")]

RESULTS = Path(os.environ.get("CUW_B04_RESULTS", "var/cuw/b04/results"))
PORTS = json.loads(COVERAGE_FILE.read_text())["site_ports"]["ports"]


@pytest.fixture(scope="module")
def box():
    b = Box().ensure()
    b.fresh_profile()
    b.start_chrome()
    b.sites_up()
    yield b
    b.sites_down()
    b.stop_chrome()


def site_check(box, check):
    """The ported cart check, side by side: the cart's {sku: qty} against the saved list's."""
    lists = [x for x in box.state(check["site"], "/lists") if x["name"] == check["list"]]
    want = dict((i["sku"], i["qty"]) for i in lists[0]["items"]) if lists else None
    got = {}
    for row in box.state(check["site"], check["query"]):
        got[row["sku"]] = got.get(row["sku"], 0) + row["qty"]
    return {"score": 1.0 if want and got == want else 0.0, "parts": [{"got": got, "expected": want}]}


def score(box, port, tmp_path):
    if port.get("site_check"):
        return site_check(box, port["site_check"])
    out = osworld({"kind": "evaluate", "evaluator": port["evaluator"]}, tmp_path)
    assert out["ok"], out
    return out


def page_part(port):
    """The port's condition on what the page shows, alone (the full check stops at its first failing part)."""
    ev = port.get("evaluator") or {}
    if not isinstance(ev.get("result"), list):
        return None
    for f, r, x in zip(ev["func"], ev["result"], ev["expected"]):
        if r["type"] == "active_tab_url_and_body_text":
            return dict(port, evaluator={"func": f, "result": r, "expected": x})
    return None


def record(variant, port, result):
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / ("site_ports_%s.json" % variant)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    data[port["id"]] = dict(result, at=time.strftime("%Y-%m-%d %H:%M:%S"))
    path.write_text(json.dumps(data, indent=1, sort_keys=True))


@pytest.mark.parametrize("port", PORTS, ids=[p["id"].split(":", 1)[1] for p in PORTS])
def test_port_oracle_passes_and_the_start_page_fails(box, port, tmp_path):
    box.sites_up([port["site"]])  # the site back to its seed: no cart, comparison or record left from another port
    start = box.op("chrome.open_url", url=port["start_url"])
    assert start["ok"], start["error"]
    before = score(box, port, tmp_path)
    page = page_part(port)
    page_before = score(box, page, tmp_path)["score"] if page else None
    receipts, half, page_half = [], None, None
    for k, step in enumerate(port["oracle"]):
        if k == len(port["oracle"]) - 1 and k > 0:
            half = score(box, port, tmp_path)  # every step but the last: half done must not pass
            page_half = score(box, page, tmp_path)["score"] if page else None
        reply = box.tool(step)
        assert reply["ok"], (step, reply["error"])
        receipts.append(reply["receipt"])
    after = score(box, port, tmp_path)
    shown = box.op("chrome.snapshot")["receipt"].get("active_tab") or {}
    result = {"score": after["score"], "score_without_oracle": before["score"],
              "parts": after["parts"], "parts_without_oracle": before["parts"],
              "final_url": shown.get("url"), "receipts": receipts}
    if half is not None:
        result.update(score_without_last_step=half["score"], parts_without_last_step=half["parts"])
    if page:
        result["page_part"] = {"start": page_before, "without_last_step": page_half,
                               "end": score(box, page, tmp_path)["score"]}
    record(box.variant, port, result)
    assert before["score"] < 1.0, "the check passes on the start page with no tool call: %s" % before
    assert half is None or half["score"] < 1.0, "the check passes with the last step left out: %s" % half
    assert after["score"] == 1.0, after
    if page:  # the page condition is not vacuous: it fails on the start page by itself, and holds at the end
        assert page_before < 1.0 and result["page_part"]["end"] == 1.0, result["page_part"]
