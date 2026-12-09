# live tests of the dispatcher's world ops (desktop.open_file, desktop.focus_window) on a the owner VM
"""Run with ``CUW_LIVE_SLOT=<slot>`` (a slot of pool you hold; see tests/conftest.py ``live_slot``); skipped
otherwise. One fresh boot of the slot, then pro_multi_2's start (Calc on the Portland desk plan, Thunderbird on the
office inbox): the file hand-off open_file exists for (a copy of the open file in Downloads, the same name in another
folder), a similar name ("desk plan.xlsx" beside "Portland desk plan.xlsx"), a second open of an open file, and
focus_window on Thunderbird with a compose window in front. About 1.5 minutes; nothing is billed."""

import shlex
from pathlib import Path

import pytest

from computeruseworld.apps import registry as reg
from computeruseworld.scenario.schema import load_yaml
from computeruseworld.scenario.scenario_files import scenario_file

WORLD = Path(__file__).resolve().parents[1]
SCENARIO = "pro_multi_2"
OPEN = "/home/user/Documents/Office/Portland desk plan.xlsx"


@pytest.fixture(scope="module")
def desk(live_session):
    live_session.reset_scenario(SCENARIO)
    doc = load_yaml(scenario_file(WORLD, SCENARIO).read_text())
    return live_session, reg.bridge_args(doc, WORLD)


def _titles(s, base):
    wins = s.op("desktop.windows", {})["receipt"]["windows"]
    return [w["title"] for w in wins if w["title"].lower().startswith(base.lower())]


def _front(s):
    return s.op("desktop.snapshot", {})["receipt"]["front"]


def test_open_file_hand_off_and_names(desk):
    s, added = desk
    launch = added["open_file"]["launch"]
    for dst in ("/home/user/Downloads/Portland desk plan.xlsx", "/home/user/Downloads/desk plan.xlsx"):
        s.client.sh_ok("mkdir -p /home/user/Downloads && cp %s %s" % (shlex.quote(OPEN), shlex.quote(dst)))
    assert len(_titles(s, "Portland desk plan.xlsx")) == 1
    # the same name from another folder: opened, not "already open"
    r = s.op("desktop.open_file", {"path": "/home/user/Downloads/Portland desk plan.xlsx", "launch": launch})
    assert r["ok"] and r["receipt"]["summary"] == "Opened the file.", r
    assert len(_titles(s, "Portland desk plan.xlsx")) == 2
    # a name that is the end of an open file's name: opened too
    r = s.op("desktop.open_file", {"path": "/home/user/Downloads/desk plan.xlsx", "launch": launch})
    assert r["ok"] and r["receipt"]["summary"] == "Opened the file.", r
    assert len(_titles(s, "desk plan.xlsx")) == 1
    # a second open of an open file: no new window, its window in front
    r = s.op("desktop.open_file", {"path": "/home/user/Downloads/desk plan.xlsx", "launch": launch})
    assert r["ok"] and r["receipt"]["summary"] in ("The file's window is in front.", "The file was already open; "
                                                   "its window is in front."), r
    assert len(_titles(s, "desk plan.xlsx")) == 1 and _front(s).lower().startswith("desk plan.xlsx")


def test_focus_window_picks_the_main_window(desk):
    s, added = desk
    aliases = added["focus_window"]["aliases"]
    reps = s.run([{"tool": "thunderbird_compose", "args": {"kind": "new", "to": ["it@kestrel.test"],
                                                           "subject": "Desk check", "body": "Testing."}}])
    assert reps[0]["ok"], reps
    r = s.op("desktop.focus_window", {"window": "Thunderbird", "aliases": aliases})
    assert r["ok"] and r["receipt"] == {"summary": "The window is in front."}, r
    front = _front(s)
    assert "Thunderbird" in front and not front.startswith("Write:"), front
    r = s.op("desktop.focus_window", {"window": "Calc", "aliases": aliases})   # three Calc windows now
    assert r["ok"] and "LibreOffice Calc" in _front(s), r
