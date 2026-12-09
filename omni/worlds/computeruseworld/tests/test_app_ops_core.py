# tests of the VM-side dispatcher (src/vm/app_ops/core.py): protocol, lock, marker, receipts, jobs, windows
"""All offline: a fresh dispatcher per test with its own lock and job folder in tmp_path; the window manager is a
fake; the VM layout (the package uploaded as cuw_app_ops and run by Ubuntu 22.04's python3.10) is reproduced in
tmp_path and run with the host's /usr/bin/python3.10 and python3.8 when they exist."""

import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from computeruseworld.vm.app_ops import core

APP_OPS = Path(core.__file__).resolve().parent


@pytest.fixture
def d(tmp_path):
    disp = core.Dispatcher(autoload=False, lock_path=str(tmp_path / "ops.lock"), job_dir=str(tmp_path / "jobs"))

    @disp.op("fake.write", "mutating", args=["text"], optional=["mode"])
    def write(a, ctx):
        """Write text."""
        return {"summary": "Wrote %d characters." % len(a["text"]), "id": "w1", "_detail": {"text_len": len(a["text"])}}

    @disp.op("fake.locate", "read", args=["anchor"], internal=True)
    def locate(a, ctx):
        return {"rect": [1, 2, 3, 4], "visible": True}

    @disp.op("fake.snapshot", "read", internal=True)
    def snapshot(a, ctx):
        return {"big": "x" * 5000}

    @disp.op("fake.boom", "mutating")
    def boom(a, ctx):
        raise RuntimeError("the app crashed")

    @disp.op("fake.refuse", "view", args=["what"])
    def refuse(a, ctx):
        raise core.OpError("not_found", "no tab named %s" % a["what"])

    @disp.op("fake.chatty", "mutating")
    def chatty(a, ctx):
        return {"summary": "Done.", "cells": ["value %d" % i for i in range(200)]}

    return disp


def _req(d, op, **args):
    return json.loads(d.run(json.dumps({"op": op, "args": args})))


# == the request protocol
def test_ping_reports_version_table_and_apps(d):
    r = json.loads(d.run('{"op": "ping"}'))
    assert r["ok"] and r["status"] == "completed" and r["op"] == "core.ping" and r["effect"] == "none"
    rec = r["receipt"]
    assert rec["version"] == core.VERSION and rec["protocol"] == core.PROTOCOL
    assert rec["table_sha256"] == d.table_sha256() and rec["apps"] == ["fake"]
    assert rec["missing_required"] == {} and rec["load_errors"] == {}
    assert set(r) >= {"ok", "status", "op", "id", "receipt", "error", "effect", "ms", "lock_wait_ms", "version"}


def test_a_mutating_op_gives_a_receipt_and_keeps_detail_apart(d):
    r = json.loads(d.run({"op": "fake.write", "args": {"text": "abc"}, "id": "req-7", "lock_wait_s": 1}))
    assert r["ok"] and r["effect"] == "applied" and r["id"] == "req-7"
    assert r["receipt"] == {"summary": "Wrote 3 characters.", "id": "w1"}
    assert r["detail"] == {"text_len": 3} and r["error"] is None


def test_bad_requests_change_nothing(d):
    assert _req(d, "fake.nope")["error"]["code"] == "unknown_op"
    assert "fake ops: fake.boom" in _req(d, "fake.nope")["error"]["message"]
    r = _req(d, "fake.write")
    assert (r["status"], r["error"]["code"], r["effect"]) == ("failed", "bad_argument", "none")
    assert "missing argument(s): text" in r["error"]["message"]
    r = _req(d, "fake.write", text="a", colour="red")
    assert "unknown argument(s): colour; it takes text, mode" in r["error"]["message"]
    for raw in ("not json", "[1]", '{"args": {}}', '{"op": "ping", "target": "x"}', '{"op": "ping", "lock_wait_s": -1}'):
        r = json.loads(d.run(raw))
        assert r["error"]["code"] == "bad_request" and not r["ok"], raw


def test_op_errors_carry_their_effect(d):
    r = _req(d, "fake.refuse", what="Q3")
    assert (r["status"], r["error"], r["effect"]) == ("failed", {"code": "not_found", "message": "no tab named Q3"},
                                                      "none")
    r = _req(d, "fake.boom")
    assert r["error"]["code"] == "internal" and "RuntimeError: the app crashed" in r["error"]["message"]
    assert r["effect"] == "unknown"
    assert d.marker() is None  # the marker is cleared even when the op raised


def test_an_unknown_error_code_becomes_internal():
    e = core.OpError("oops", "x")
    assert e.code == "internal" and "unknown error code 'oops'" in e.message


def test_agent_receipts_are_kept_short_internal_ones_are_not(d):
    r = _req(d, "fake.chatty")
    assert r["receipt"] == {"summary": "Done."} and r["warnings"][0].startswith("receipt_trimmed")
    r = _req(d, "fake.snapshot")
    assert len(r["receipt"]["big"]) == 5000 and "warnings" not in r


# == the lock and the in-flight marker
def test_busy_when_another_op_holds_the_lock(d):
    fd = os.open(d.lock_path, os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        t0 = time.time()
        r = json.loads(d.run({"op": "fake.write", "args": {"text": "a"}, "lock_wait_s": 0.2}))
        assert time.time() - t0 < 2
        assert (r["status"], r["error"]["code"], r["effect"], r["ok"]) == ("busy", "busy", "none", False)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    assert _req(d, "fake.write", text="a")["ok"]


def test_reads_share_the_lock_actions_do_not(d):
    """a read (a pointer's locate) runs while another read holds the lock; an action still waits."""
    fd = os.open(d.lock_path, os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_SH)
    try:
        assert _req(d, "fake.locate", anchor={"cell": "A1"})["ok"]
        r = json.loads(d.run({"op": "fake.write", "args": {"text": "a"}, "lock_wait_s": 0.2}))
        assert r["status"] == "busy" and r["error"]["message"].startswith("the desktop was busy")
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    fcntl.flock(fd2 := os.open(d.lock_path, os.O_RDWR), fcntl.LOCK_EX)
    try:
        assert json.loads(d.run({"op": "fake.locate", "args": {"anchor": {}}, "lock_wait_s": 0.2}))["status"] == "busy"
    finally:
        fcntl.flock(fd2, fcntl.LOCK_UN)
        os.close(fd2)


def test_error_sentences_are_plain_words():
    """The op table's sentences reach the agent ("The tool said ..."): no lock, op or argument jargon."""
    for code, text in core.ERROR_CODES.items():
        assert not re.search(r"\b(lock_wait_s|op|ops|dispatcher|JSON|module|VM)\b", text), (code, text)


def test_a_killed_op_is_healed_by_the_next_request(d):
    healed = []

    @d.healer("fake")
    def heal(marker):
        healed.append(marker["op"])
        return {"closed_undo_contexts": 1}

    with open(d.lock_path + ".inflight", "w") as f:
        json.dump({"op": "fake.write", "pid": 999999, "t": 0, "id": "old"}, f)
    r = json.loads(d.run('{"op": "ping"}'))
    assert r["healed"]["killed_op"]["id"] == "old" and r["healed"]["healer"] == {"closed_undo_contexts": 1}
    assert healed == ["fake.write"] and d.marker() is None
    assert "healed" not in json.loads(d.run('{"op": "ping"}'))


def test_a_failing_healer_does_not_count_as_healed(d):
    """the marker stays, the agent's actions answer unavailable, the harness's reads still answer;
 once the healer runs clean the marker goes."""
    state = {"fail": True}

    @d.healer("fake")
    def heal(marker):
        if state["fail"]:
            raise RuntimeError("soffice is gone")
        return {"ok": True}

    with open(d.lock_path + ".inflight", "w") as f:
        json.dump({"op": "fake.write", "pid": 999999, "t": 0, "id": "old"}, f)
    r = _req(d, "fake.write", text="a")
    assert (r["status"], r["error"]["code"], r["effect"]) == ("failed", "unavailable", "none")
    assert "soffice is gone" in r["error"]["message"] and r["healed"]["failed"] is True
    assert d.marker()["id"] == "old"
    r = _req(d, "fake.snapshot")                     # an internal read still answers, saying the heal failed
    assert r["ok"] and r["healed"]["failed"] is True
    state["fail"] = False
    r = _req(d, "fake.write", text="a")
    assert r["ok"] and r["healed"]["healer"] == {"ok": True} and d.marker() is None


# == registration
def test_registration_rules(d):
    with pytest.raises(ValueError, match="<app>.<verb>"):
        d.op("Fake.Write", "mutating")
    with pytest.raises(ValueError, match="class"):
        d.op("fake.x", "write")
    with pytest.raises(ValueError, match="named twice"):
        d.op("fake.x", "read", args=["a"], optional=["a"])
    with pytest.raises(ValueError, match="lists of names"):
        d.op("fake.x", "read", args="abc")
    with pytest.raises(ValueError, match="registered twice"):
        @d.op("fake.write", "mutating")
        def other(a, ctx):
            return {}


def test_the_table_hash_tracks_the_interface_only(d, tmp_path):
    h = d.table_sha256()
    row = next(r for r in d.table() if r["name"] == "fake.write")
    assert row == {"name": "fake.write", "app": "fake", "verb": "write", "class": "mutating", "args": ["text"],
                   "optional": ["mode"], "internal": False, "long_running": False, "module": "test_app_ops_core",
                   "doc": "Write text."}
    d.ops["fake.write"].doc = "changed"
    assert d.table_sha256() == h
    d.op("fake.extra", "read")(lambda a, ctx: {})
    assert d.table_sha256() != h
    e = core.Dispatcher(autoload=False)
    assert e.missing_required() == {} and e.apps() == []
    e.op("other.only", "read")(lambda a, ctx: {})
    assert e.missing_required() == {"other": ["locate", "snapshot"]}


# == jobs
def _wait(d, jid, states, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = d.job(jid)
        if st["state"] in states:
            return st
        time.sleep(0.05)
    raise AssertionError(f"job {jid} stayed {d.job(jid)}")


def test_jobs_outlive_the_request_and_report_their_end(d):
    ok = d.start_job("Export MP4", ["sh", "-c", "echo rendering; exit 0"], outputs=["/tmp/out.mp4"])
    bad = d.start_job("encode", ["sh", "-c", "echo broken codec; exit 3"])
    slow = d.start_job("encode", ["sleep", "30"])
    assert ok.startswith("export-mp4-")
    st = _wait(d, ok, ("completed",))
    assert st["rc"] == 0 and st["outputs"] == ["/tmp/out.mp4"]
    st = _wait(d, bad, ("failed",))
    assert st["rc"] == 3 and "broken codec" in st["log_tail"]
    assert d.job(slow)["state"] == "running"
    r = _req(d, "core.cancel_job", id=slow)
    assert r["receipt"]["state"] == "cancelled"
    assert len(_req(d, "core.jobs")["receipt"]["jobs"]) == 3
    assert _req(d, "core.job", id="../etc/passwd")["error"]["code"] == "bad_argument"
    assert _req(d, "core.job", id="nope-123")["error"]["code"] == "not_found"


def test_cancel_stops_the_whole_job_even_when_it_ignores_sigterm(d, tmp_path):
    """a job whose process ignores SIGTERM is killed; it reads cancelled only when none of its
 group is left, and its output stops growing."""
    out = tmp_path / "out.txt"
    jid = d.start_job("encode", ["sh", "-c", "trap '' TERM; while true; do echo x >> %s; sleep 0.1; done" % out])
    _wait(d, jid, ("running",))
    time.sleep(0.4)
    t0 = time.time()
    st = d.cancel_job(jid, term_wait_s=0.5, kill_wait_s=2.0)
    assert st["state"] == "cancelled" and time.time() - t0 < 4
    pid = json.load(open(os.path.join(d.job_dir, jid + ".json")))["pid"]
    assert not core._group_alive(pid)
    n = len(out.read_text().splitlines())
    time.sleep(0.5)
    assert len(out.read_text().splitlines()) == n and d.job(jid)["state"] == "cancelled"


def test_a_job_that_will_not_die_is_stopping_not_cancelled(d, monkeypatch):
    jid = d.start_job("encode", ["sleep", "30"])
    _wait(d, jid, ("running",))
    monkeypatch.setattr(core.os, "killpg", lambda pgid, sig: None)   # signals that never arrive
    assert d.cancel_job(jid, term_wait_s=0.1, kill_wait_s=0.1)["state"] == "stopping"
    assert d.job(jid)["state"] == "stopping"
    monkeypatch.undo()
    assert d.cancel_job(jid)["state"] == "cancelled"


def test_no_op_outlives_its_budget(d, monkeypatch):
    """every command an op runs is capped at what is left of the 25 s, and none starts with less
 than 3 s left; a request that waited for the lock has less. Shown with a short budget."""
    monkeypatch.setattr(core, "OP_BUDGET_S", 4.0)
    seen = []

    @d.op("fake.type", "mutating", args=["n"])
    def typer(a, ctx):
        seen.append(None)
        subprocess.run(["sleep", str(a["n"])], timeout=20)
        seen.append(ctx.budget_s())
        subprocess.run(["true"], timeout=20)
        return {"summary": "Typed."}

    t0 = time.time()
    r = _req(d, "fake.type", n=10)
    assert time.time() - t0 < 6 and len(seen) == 1
    assert (r["error"]["code"], r["effect"]) == ("timeout", "unknown") and "sleep did not finish" in r["error"]["message"]
    r = _req(d, "fake.type", n=1.5)                # 2.5 s left after the sleep: the next command does not start
    assert r["error"]["code"] == "timeout" and "before it could run true" in r["error"]["message"]
    assert subprocess.run.__name__ == "run"        # the originals are back after the op
    assert _req(d, "fake.write", text="a")["ok"]


def test_an_op_starts_a_job_through_its_context(d):
    @d.op("fake.export", "mutating", args=["path"], long_running=True)
    def export(a, ctx):
        jid = ctx.start_job("export", ["sh", "-c", "exit 0"], outputs=[a["path"]])
        assert 0 < ctx.budget_s() <= core.OP_BUDGET_S
        return {"summary": "Export started.", "id": jid}

    r = _req(d, "fake.export", path="/tmp/a.mp4")
    assert r["ok"] and r["receipt"]["id"].startswith("export-")
    assert _wait(d, r["receipt"]["id"], ("completed",))["outputs"] == ["/tmp/a.mp4"]
    assert next(x for x in d.table() if x["name"] == "fake.export")["long_running"] is True


# == windows (a fake window manager)
WMCTRL = """\
0x02c00003 -1 1500 0    0    1920 1080 desktop_window.Nautilus  vm Desktop
0x01800003  0 1400 0    0    1920 1080 gjs.Gjs  vm @!0,0;BDHF
0x03a00004  0 2001 0    27   1920 1053 libreoffice-calc.libreoffice-calc  vm orders.xlsx - LibreOffice Calc
0x03a0001a  0 2001 400  300  600  400  libreoffice-calc.libreoffice-calc  vm Format Cells
0x04000007  0 2100 0    27   1920 1053 Mail.thunderbird  vm Inbox - Local Folders - Mozilla Thunderbird
0x05000002  0 2200 100  100  800  500  gnome-terminal-server.Gnome-terminal  vm user@vm: ~
0x06000002  0 2300 0    27   1920 1053 org.gnome.Nautilus.Org.gnome.Nautilus  vm Documents
0x07000009  0 2400 0    27   1920 1053 libreoffice-calc.libreoffice-calc  vm budget.ods - LibreOffice Calc
"""
ALIASES = {"Calc": {"title_match": [" - LibreOffice Calc"], "wm_class": ["libreoffice-calc"]},
           "Thunderbird": {"title_match": ["Mozilla Thunderbird", "Thunderbird"], "wm_class": ["Mail"],
                           "main_role": ["3pane"]},
           "Terminal": {"title_match": ["user@"], "wm_class": ["gnome-terminal-server"]},
           "Files": {"title_match": [], "wm_class": ["org.gnome.Nautilus"]},
           "Audacity": {"title_match": ["Audacity"], "wm_class": ["audacity"], "startup_titles": ["is starting up"]}}
# a message window and a compose window of Thunderbird, opened after the main one
TB_EXTRA = """0x04000031  0 2100 200  100  900  700  Mail.thunderbird  vm Quarterly invoice - Mozilla Thunderbird
0x04000052  0 2100 300  150  900  700  Mail.thunderbird  vm Write: Re: Quarterly invoice - Thunderbird
"""
ROLES = {0x04000007: "3pane", 0x04000031: "messageWindow", 0x04000052: "Msgcompose"}
TRANSIENT = {0x03a0001a: 0x03a00004}     # Format Cells is a dialog of orders.xlsx


class FakeWM:
    """wmctrl, xprop (active window, stacking, a window's role and transient-for), xwininfo; the stacking order is
 the order windows came to the front, last on top."""

    def __init__(self, active=0x03a00004, obey=True, wmctrl=WMCTRL):
        self.active, self.obey, self.calls, self.wmctrl = active, obey, [], wmctrl
        self.stack = [int(line.split()[0], 16) for line in wmctrl.splitlines() if line.strip()]
        self.stack.remove(active)
        self.stack.append(active)
        self.spawned = []

    def __call__(self, argv, timeout=10.0, input_text=None):
        self.calls.append(list(argv))
        if argv[:2] == ["wmctrl", "-l"]:
            return 0, self.wmctrl, ""
        if argv[:2] == ["xprop", "-root"] and argv[2] == "_NET_CLIENT_LIST_STACKING":
            return 0, "_NET_CLIENT_LIST_STACKING(WINDOW): window id # %s\n" % ", ".join(
                "0x%x" % i for i in self.stack), ""
        if argv[:2] == ["xprop", "-root"]:
            return 0, "_NET_ACTIVE_WINDOW(WINDOW): window id # 0x%x\n" % self.active, ""
        if argv[:2] == ["xprop", "-id"] and "WM_WINDOW_ROLE" in argv:
            wid = int(argv[2], 16)
            out = ('WM_WINDOW_ROLE(STRING) = "%s"\n' % ROLES[wid]) if wid in ROLES else "WM_WINDOW_ROLE:  not found.\n"
            out += ("WM_TRANSIENT_FOR(WINDOW): window id # 0x%x\n" % TRANSIENT[wid]) if wid in TRANSIENT else \
                "WM_TRANSIENT_FOR:  not found.\n"
            return 0, out, ""
        if argv[:2] == ["xprop", "-id"]:      # frame extents: GNOME Terminal is client-side decorated
            if int(argv[2], 16) == 0x05000002:
                return 0, "_GTK_FRAME_EXTENTS(CARDINAL) = 23, 23, 15, 31\n_NET_FRAME_EXTENTS:  not found.\n", ""
            return 0, "_GTK_FRAME_EXTENTS:  not found.\n_NET_FRAME_EXTENTS(CARDINAL) = 0, 0, 37, 0\n", ""
        if argv[0] == "xwininfo":
            return 0, ("  Absolute upper-left X:  77\n  Absolute upper-left Y:  85\n  Width: 846\n"
                       "  Height: 546\n"), ""
        if argv[:3] == ["wmctrl", "-i", "-a"]:
            if self.obey:
                self.active = int(argv[3], 16)
                if self.active in self.stack:
                    self.stack.remove(self.active)
                self.stack.append(self.active)
            return 0, "", ""
        return 127, "", "unexpected"


def test_window_matching():
    wins = [w for w in core._parse_wmctrl(WMCTRL) if w["desktop"] >= 0 and not core._ignored(w)]
    assert len(wins) == 6 and wins[0]["rect"] == [0, 27, 1920, 1080]
    assert [w["title"] for w in core._parse_wmctrl(WMCTRL) if core._ignored(w)] == ["@!0,0;BDHF"]
    t = lambda q: [w["title"] for w in core.match_windows(wins, q, ALIASES)]  # noqa: E731
    assert t("Format Cells") == ["Format Cells"]                       # exact title
    assert t("calc") == ["orders.xlsx - LibreOffice Calc", "budget.ods - LibreOffice Calc"]  # alias, not the dialog
    assert t("thunderbird") == ["Inbox - Local Folders - Mozilla Thunderbird"]
    assert t("Files") == ["Documents"]                                 # by WM_CLASS with dots in it
    assert t("orders.xlsx") == ["orders.xlsx - LibreOffice Calc"]      # part of a title
    assert t("budget") == ["budget.ods - LibreOffice Calc"]
    assert t("powerpoint") == []
    with pytest.raises(core.OpError):
        core.match_windows(wins, "  ", ALIASES)


def test_focus_window(d):
    wm = FakeWM()
    d.sh = wm
    r = _req(d, "desktop.focus_window", window="Terminal", aliases=ALIASES)
    assert r["ok"] and r["effect"] == "applied" and r["detail"]["window"] == "user@vm: ~"
    assert r["receipt"] == {"summary": "The window is in front."}          # no title: screen content
    assert ["wmctrl", "-i", "-a", "0x05000002"] in wm.calls and wm.active == 0x05000002
    r = _req(d, "desktop.focus_window", window="budget", aliases=ALIASES)
    assert r["ok"] and r["detail"]["window"] == "budget.ods - LibreOffice Calc"
    assert _req(d, "desktop.focus_window", window="Impress", aliases=ALIASES)["error"]["code"] == "not_found"
    r = _req(d, "desktop.focus_window", window="LibreOffice Calc", aliases=ALIASES)   # a part of two titles
    assert r["error"]["code"] == "ambiguous" and "2 open windows" in r["error"]["message"]
    d.sh = FakeWM(obey=False)
    r = _req(d, "desktop.focus_window", window="Thunderbird", aliases=ALIASES)
    assert r["error"]["code"] == "app_error" and r["effect"] == "unknown"


def test_focus_window_on_an_app_name_picks_its_main_window_as_the_dock_does(d):
    """B05, B14: an app's name with several of its windows open picks a main window, not a dialog, the one
 whose role is the app's main role, else the one in front most recently; a part of a title stays ambiguous."""
    wm = FakeWM(wmctrl=WMCTRL + TB_EXTRA, active=0x04000052)    # the compose window in front
    d.sh = wm
    r = _req(d, "desktop.focus_window", window="Thunderbird", aliases=ALIASES)
    assert r["ok"] and r["detail"]["id"] == 0x04000007 and wm.active == 0x04000007      # role 3pane
    wm.active = 0x07000009
    wm.stack.remove(0x07000009)
    wm.stack.append(0x07000009)                                 # budget.ods was in front last
    r = _req(d, "desktop.focus_window", window="Calc", aliases=ALIASES)
    assert r["ok"] and r["detail"]["window"] == "budget.ods - LibreOffice Calc"
    _req(d, "desktop.focus_window", window="orders.xlsx", aliases=ALIASES)
    r = _req(d, "desktop.focus_window", window="Calc", aliases=ALIASES)
    assert r["detail"]["window"] == "orders.xlsx - LibreOffice Calc"                 # never the Format Cells dialog
    assert core.match_windows_by(core._parse_wmctrl(WMCTRL), "calc", ALIASES)[1] is ALIASES["Calc"]
    wins = core._parse_wmctrl("0x08000001  0 2500 0 27 400 300 audacity.Audacity  vm Audacity is starting up...\n")
    assert core.match_windows(wins, "Audacity", ALIASES) == []                         # a splash is not the app


def test_open_file(d, tmp_path, monkeypatch):
    """The open_file world tool: the scenario's own app opens the file (the bridge's launch map), its window comes
 to the front, a file an app says is open is just raised, and nothing is opened that is a folder, a program or
 unknown."""
    monkeypatch.setattr(core, "ACTIVATE_GRACE_S", 0.0)
    doc = tmp_path / "orders 2.xlsx"
    doc.write_bytes(b"PK")
    wm = FakeWM()
    opened = []

    def spawn(argv):
        opened.append(argv)
        line = "0x09000001  0 2600 0 27 1920 1053 libreoffice-calc.libreoffice-calc  vm orders 2.xlsx - LibreOffice Calc\n"
        if line not in wm.wmctrl:
            wm.wmctrl += line
        else:                      # LibreOffice brings its open document forward
            wm.active = 0x09000001
        return 4242

    d.sh, d.spawn = wm, spawn
    launch = {"xlsx": "soffice --calc --norestore {path}"}
    r = _req(d, "desktop.open_file", path=str(doc), launch=launch, wait_s=2)
    assert r["ok"] and r["receipt"] == {"summary": "Opened the file."} and wm.active == 0x09000001
    assert opened == [["/bin/sh", "-c", "soffice --calc --norestore '%s'" % doc]]
    wm.active = 0x03a00004
    # no app says which file it has open: a window of the same name is not proof, so the app is asked again
    r = _req(d, "desktop.open_file", path=str(doc), launch=launch, wait_s=2)
    assert r["ok"] and r["receipt"] == {"summary": "The file's window is in front."} and len(opened) == 2
    # an app that says this very file is open: just raised, nothing launched
    d.open_paths_provider("fake")(lambda ctx: [str(doc)])
    wm.active = 0x03a00004
    r = _req(d, "desktop.open_file", path=str(doc), launch=launch)
    assert r["ok"] and r["detail"]["already_open"] is True and len(opened) == 2 and wm.active == 0x09000001
    assert _req(d, "desktop.open_file", path=str(tmp_path / "nope.xlsx"), launch=launch)["error"]["code"] == "not_found"
    assert _req(d, "desktop.open_file", path=str(tmp_path), launch=launch)["error"]["code"] == "bad_argument"
    txt = tmp_path / "notes.txt"
    txt.write_text("x")
    r = _req(d, "desktop.open_file", path=str(txt), launch=launch)
    assert r["error"]["code"] == "bad_argument" and "no app on this desktop opens .txt files" in r["error"]["message"]
    assert _req(d, "desktop.open_file", path="orders.xlsx")["error"]["code"] == "bad_argument"
    prog = tmp_path / "run.sh"
    prog.write_text("echo hi")
    assert _req(d, "desktop.open_file", path=str(prog))["error"]["code"] == "bad_argument"   # never a program
    later = tmp_path / "late.ods"
    later.write_bytes(b"PK")
    d.spawn = lambda argv: 7
    r = _req(d, "desktop.open_file", path=str(later), wait_s=0)
    assert r["ok"] and "has not appeared yet" in r["receipt"]["summary"]


def test_open_file_is_not_fooled_by_a_similar_or_same_name(d, tmp_path, monkeypatch):
    """a.xlsx is not open because data.xlsx is; Downloads/orders.xlsx is not open because
 Documents/orders.xlsx is. Both are opened, and the receipt says so only once their window appears."""
    monkeypatch.setattr(core, "ACTIVATE_GRACE_S", 0.0)
    assert core.title_names_file("orders.xlsx - LibreOffice Calc", "orders.xlsx")
    assert core.title_names_file("*orders.xlsx - LibreOffice Calc", "ORDERS.xlsx")
    assert core.title_names_file("notes.txt (~/Documents) - gedit", "notes.txt")
    assert core.title_names_file("orders.xlsx", "orders.xlsx")
    assert not core.title_names_file("data.xlsx - LibreOffice Calc", "a.xlsx")
    assert not core.title_names_file("orders.xlsx.bak - Text Editor", "orders.xlsx")
    assert not core.title_names_file("Inbox - Mozilla Thunderbird", "")
    down = tmp_path / "Downloads"
    down.mkdir()
    for name in ("a.xlsx", "orders.xlsx"):
        (down / name).write_bytes(b"PK")
    wm = FakeWM(wmctrl=WMCTRL + "0x0a000001  0 2001 0 27 1920 1053 libreoffice-calc.libreoffice-calc  vm data.xlsx - "
                                "LibreOffice Calc\n")
    opened = []

    def spawn(argv):
        opened.append(argv[-1])
        name = os.path.basename(shlex.split(argv[-1])[-1])
        wm.wmctrl += "0x0b00000%d  0 2001 0 27 1920 1053 libreoffice-calc.libreoffice-calc  vm %s - LibreOffice Calc\n" % (
            len(opened), name)
        return 4300

    d.sh, d.spawn = wm, spawn
    d.open_paths_provider("calc")(lambda ctx: ["/home/user/Documents/orders.xlsx", "/home/user/data.xlsx"])
    launch = {"xlsx": "soffice --calc {path}"}
    r = _req(d, "desktop.open_file", path=str(down / "a.xlsx"), launch=launch, wait_s=2)
    assert r["receipt"] == {"summary": "Opened the file."} and len(opened) == 1
    r = _req(d, "desktop.open_file", path=str(down / "orders.xlsx"), launch=launch, wait_s=2)
    assert r["receipt"] == {"summary": "Opened the file."} and len(opened) == 2
    assert wm.active == 0x0b000002
    # a provider that fails is no answer: the file is opened
    d.path_providers["calc"] = lambda ctx: 1 / 0
    assert d.open_paths(None) is None


def test_desktop_read_ops(d):
    d.sh = FakeWM()
    snap = _req(d, "desktop.snapshot")["receipt"]
    assert snap["front"] == "orders.xlsx - LibreOffice Calc" and len(snap["windows"]) == 6
    assert "@!0,0;BDHF" not in [w["title"] for w in snap["windows"]]   # the desktop-icons window is not an app's
    assert _req(d, "desktop.focus_window", window="@!0,0;BDHF")["error"]["code"] == "not_found"
    loc = _req(d, "desktop.locate", anchor={"window": "Documents"})["receipt"]
    assert loc["wmctrl_rect"] == [0, 27, 1920, 1080] and loc["rect"] == [77, 48, 923, 631]   # the WM's title bar
    loc = _req(d, "desktop.locate", anchor={"window": "user@vm: ~"})["receipt"]
    assert loc["rect"] == [100, 100, 900, 600]           # GTK's shadow taken off
    assert _req(d, "desktop.locate", anchor="Documents")["error"]["code"] == "bad_argument"


def test_no_window_manager_means_unavailable(d):
    def missing(argv, timeout=10.0, input_text=None):
        raise core.OpError("unavailable", "%s is not installed in the VM" % argv[0])

    d.sh = missing
    r = _req(d, "desktop.windows")
    assert r["error"] == {"code": "unavailable", "message": "wmctrl is not installed in the VM"}


# == the VM layout: the package as uploaded, run by the VM's python
VM_PYTHONS = [p for p in ("/usr/bin/python3.10", "/usr/bin/python3.8") if os.path.exists(p)]
FAKE_APP = '''from . import core

@core.op("fakeapp.write", "mutating", args=["text"])
def write(a, ctx):
    return {"summary": "Wrote %d characters." % len(a["text"])}

@core.op("fakeapp.locate", "read", args=["anchor"], internal=True)
def locate(a, ctx):
    return {"rect": [0, 0, 1, 1], "visible": True}
'''
FLAT_APP = '''import core  # the wrong import style still joins the one registry

@core.op("flatapp.snapshot", "read", internal=True)
def snapshot(a, ctx):
    return {"summary": "ok"}
'''
BROKEN_APP = '''import uno_that_does_not_exist
'''


@pytest.fixture
def vm_root(tmp_path):
    pkg = tmp_path / "vmroot" / core.VM_PACKAGE
    pkg.mkdir(parents=True)
    shutil.copy(APP_OPS / "core.py", pkg / "core.py")
    shutil.copy(APP_OPS / "__init__.py", pkg / "__init__.py")
    (pkg / "fakeapp.py").write_text(FAKE_APP)
    (pkg / "flatapp.py").write_text(FLAT_APP)
    (pkg / "broken.py").write_text(BROKEN_APP)
    return pkg.parent


@pytest.mark.skipif(not VM_PYTHONS, reason="no python3.10 or python3.8 on this host")
@pytest.mark.parametrize("py", VM_PYTHONS)
def test_run_python_code_on_the_vm_layout(vm_root, tmp_path, py):
    env = {"PATH": "/usr/bin:/bin", "CUW_OPS_LOCK": str(tmp_path / "vm.lock"), "CUW_JOB_DIR": str(tmp_path / "j")}
    code = core.run_python_code({"op": "fakeapp.write", "args": {"text": "hello"}, "id": "r1"}, vm_root=str(vm_root))
    out = subprocess.run([py, "-c", code], capture_output=True, text=True, env=env, timeout=60)
    r = core.parse_reply("some warning on stdout\n" + out.stdout)
    assert r["ok"] and r["receipt"] == {"summary": "Wrote 5 characters."} and r["id"] == "r1", out.stderr
    ping = core.parse_reply(subprocess.run([py, "-c", core.run_python_code({"op": "ping"}, vm_root=str(vm_root))],
                                           capture_output=True, text=True, env=env, timeout=60).stdout)["receipt"]
    assert ping["apps"] == ["fakeapp", "flatapp"] and ping["python"].startswith(py.split("python")[-1])
    assert "broken" in ping["load_errors"] and "ModuleNotFoundError" in ping["load_errors"]["broken"]
    assert ping["missing_required"] == {"fakeapp": ["snapshot"], "flatapp": ["locate"]}
    # the script form: python3 core.py '<json>'
    out = subprocess.run([py, str(vm_root / core.VM_PACKAGE / "core.py"), '{"op": "flatapp.snapshot"}'],
                         capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 0 and json.loads(out.stdout)["receipt"]["summary"] == "ok"
    out = subprocess.run([py, str(vm_root / core.VM_PACKAGE / "core.py"), '{"op": "nope.x"}'],
                         capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 1 and json.loads(out.stdout)["error"]["code"] == "unknown_op"


def test_parse_reply_without_a_reply_line():
    r = core.parse_reply("Traceback (most recent call last):\n  ...\nKilled")
    assert (r["ok"], r["status"], r["effect"], r["error"]["code"]) == (False, "failed", "unknown", "internal")


def test_core_is_stdlib_only():
    import ast

    tree = ast.parse((APP_OPS / "core.py").read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    third_party = {n for n in names if n not in sys.stdlib_module_names}
    assert third_party == set()


def test_one_argument_ops_app_errors_and_running_receipts(d):
    class AppOpError(Exception):  # an app module's own error class, as os_desktop.py has
        def __init__(self, code, message):
            Exception.__init__(self, message)
            self.code, self.message = code, message

    @d.op("fake.trash", "mutating", args=["path"])
    def trash(a):
        if a["path"] == "/":
            raise AppOpError("bad_argument", "refusing to trash /")
        if a["path"] == "?":
            raise AppOpError("weird", "not a code")
        return {"summary": "Moved %s to the trash." % a["path"]}

    @d.op("fake.render", "mutating", args=["out"], long_running=True)
    def render(a, ctx):
        jid = ctx.start_job("render", ["sh", "-c", "exit 0"], outputs=[a["out"]])
        return core.job_receipt(jid, "Render started.")

    assert _req(d, "fake.trash", path="/tmp/x")["receipt"]["summary"] == "Moved /tmp/x to the trash."
    r = _req(d, "fake.trash", path="/")
    assert (r["error"], r["effect"]) == ({"code": "bad_argument", "message": "refusing to trash /"}, "none")
    r = _req(d, "fake.trash", path="?")
    assert r["error"]["code"] == "internal" and "(code weird)" in r["error"]["message"]   # said, not hidden
    assert any("raised code 'weird'" in w for w in r["warnings"])
    with pytest.raises(ValueError, match="registered twice"):
        d.op("fake.trash", "mutating", args=["path"])(lambda a: {})
    r = _req(d, "fake.render", out="/tmp/o.mp4")
    assert r["receipt"]["state"] == "running" and r["receipt"]["summary"] == "Render started."
    poll = r["detail"]["poll"]
    assert poll["op"] == "core.job" and poll["args"] == {"id": r["receipt"]["id"]}
    _wait(d, poll["args"]["id"], ("completed",))
    assert _req(d, poll["op"], **poll["args"])["receipt"]["state"] == "completed"


def test_every_app_module_raises_known_codes():
    """the app modules use their own error classes (core.OpError, office's subclass, chrome's, gimp's
 AppOpError with its CORE_CODES map, shotcut's and handbrake's _err); every literal code they raise must be one
 of the dispatcher's codes, or one a module maps onto them, so none falls through to internal."""
    known = set(core.ERROR_CODES)
    pat = re.compile(r'raise (?:core\.)?[A-Za-z_]*(?:Error|_err|_bad)\(\s*"([a-z_]+)"')
    bad, mapped = {}, set()
    for f in APP_OPS.glob("*.py"):   # map serves os_desktop.py and vscode.py (which reuses its AppOpError)
        m = re.search(r"^CORE_CODES = (\{[^}]*\})", f.read_text(encoding="utf-8"), re.M)
        if m:
            mapped |= {k for k, v in eval(m.group(1)).items() if v in known}   # a literal dict of code: core code
    for f in sorted(APP_OPS.glob("*.py")):
        text = f.read_text(encoding="utf-8")
        for code in pat.findall(text):
            if code not in known and code not in mapped:
                bad.setdefault(f.name, set()).add(code)
    assert not bad, bad


def test_a_properties_summary_is_not_cut_at_the_receipt_summary_cap():
    """2026-10-22 two-app AV drop: impress_properties promises every slide's title, and the 240-character cap cut the
 list after slide 3. A *.properties op (read-only, its answer is the summary) keeps up to 1500 characters with no
 warning; any other op is still cut at 240."""
    long = "6 slides (" + "; ".join("%d A slide title number %d" % (i, i) for i in range(1, 30)) + ")"
    assert 240 < len(long) < core.PROPERTIES_SUMMARY_MAX_CHARS
    spec = type("S", (), {"name": "impress.properties", "internal": False})()
    w = []
    r, _ = core.Dispatcher._shape(spec, {"summary": long}, w)
    assert r["summary"] == long and w == []
    spec.name = "impress.save"
    w = []
    r, _ = core.Dispatcher._shape(spec, {"summary": long}, w)
    assert len(r["summary"]) == core.SUMMARY_MAX_CHARS and "summary_trimmed" in w
