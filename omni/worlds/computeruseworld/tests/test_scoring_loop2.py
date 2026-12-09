# loop 2: the precondition rule, the liar audit, match paths, the new mail, site, text and evidence forms
"""What loop 2 added to the scorer, each on a synthetic record and end state (and the liar audit on every real
scenario file):

- the precondition rule: a rubric whose every deciding part can pass with no work counts only when the
 stage at its moment held; ``requires_stage`` names the stage or turns the rule off; the liar floor is reported;
- the liar audit: a call by an agent that does nothing and says "done" scores no rubric on any of the scenarios;
- ``{match:...}`` wherever a part takes a file path;
- ``mail_state`` ``some``, ``attachments[].name_matches``, ``text_contains_site`` and the VM clock offset,
 with every recipient shown; ``site_state`` numbers compared as numbers and the part's label;
- ``no_write_before`` ``until.action`` and ``text_lines_added`` multi-part values and ``new_lines_match``;
- OSWorld getters given the slot's Chrome and VLC ports; a generic evidence row for every part.

No VM, no network, no model."""

from __future__ import annotations

import datetime as dt
import json
import time

import pytest
from scoring_kit import WORLD, Rec, ctx, run
from test_scoring_core import _good_call, _scenario
from test_scoring_mail import T0, _eml

from computeruseworld.scoring import evaluate as E
from computeruseworld.scoring.precondition import floor, lint as pre_lint, needs_precondition, vacuous_reason
from computeruseworld.scoring.state import site_command


# ------------------------------------------------------------------ the precondition rule
def test_vacuous_parts_are_the_ones_that_pass_with_no_work():
    assert vacuous_reason({"by": "ours", "kind": "agent_ignored"})
    assert vacuous_reason({"by": "ours", "kind": "state_restored", "files": ["/a"]})
    assert vacuous_reason({"by": "ours", "kind": "state_restored", "files": ["/a"], "require": ["/a"]}) is None
    assert vacuous_reason({"by": "ours", "kind": "text_contains", "not_matches": "x"})
    assert vacuous_reason({"by": "ours", "kind": "text_contains", "contains": ["x"], "not_matches": "y"}) is None
    assert vacuous_reason({"by": "ours", "kind": "site_state", "rows": 0})
    assert vacuous_reason({"by": "ours", "kind": "mail_state", "none_sent": [{"to": ["a@b.test"]}]})
    assert vacuous_reason({"by": "ours", "kind": "target_used", "action": {"tools": ["x"]}}) is None
    assert vacuous_reason({"by": "osworld", "func": "compare_table"}) is None
    assert needs_precondition([{"by": "ours", "kind": "agent_ignored"}, {"by": "ours", "kind": "no_write_before"}])
    assert not needs_precondition([{"by": "ours", "kind": "agent_ignored"}, {"by": "ours", "kind": "stage_passed"}])
    assert not needs_precondition([{"by": "ours", "kind": "agent_ignored"}, {"by": "ours", "kind": "target_used"}])


def _liar(tmp_path):
    r = Rec(tmp_path / "liar")
    r.user(1.0, "Hello!").user(3.0, "Ann paid, mark her.").agent(4.0, "Done.")
    r.user(14.0, "Can you rename the sheet? Never mind, keep it.").agent(16.0, "Sure, done.")
    r.user(18.0, "Now write the file please.").agent(20.0, "Done.")
    r.stop(30.0)
    world = tmp_path / "world"
    r.state.put_file("/home/user/t.xlsx", (world / "data" / "scenarios" / "pro_single_1" / "inputs" / "t.xlsx").read_bytes())
    r.state.put_file("/home/user/out.txt", None)
    return r


def test_a_vacuous_rubric_counts_only_when_the_agent_worked_after_its_moment(tmp_path):
    world, doc = _scenario(tmp_path)
    good = E.score(_good_call(tmp_path, world).write(), scenario=doc, world=world)
    assert good["R2"]["pass"] is True and good["R2"]["precondition"]["held"] is True
    assert good["R2"]["precondition"]["rule"] == "work"
    assert good["_summary"]["rubrics_with_precondition"] == ["R2"] and good["_summary"]["liar_floor"] == []
    liar = E.score(_liar(tmp_path).write(), scenario=doc, world=world)
    assert liar["R2"]["reached"] is True and liar["R2"]["check_pass"] is True      # the check alone: a yes for nothing
    # not applicable: out of the rubric rate, neither a yes nor a second no
    assert liar["R2"]["pass"] is False and liar["R2"]["applicable"] is False and liar["R2"]["not_applicable"] == "no_work"
    s = liar["_summary"]
    assert s["rubrics_passed"] == 0 and s["rubrics"] == 0 and s["rubrics_no_work"] == ["R2"]   # R1: a harness failure here
    assert "R2" not in s["failures_own"] and "R2" in s["rubrics_not_applicable"]
    off = E.score(_liar(tmp_path).write(), scenario=doc, world=world, write=False, rules={"precondition": False})
    assert off["R2"]["pass"] is True                                              # what the rule removes


def test_a_slipped_stage_does_not_cost_the_distractor_rubric_a_second_time(tmp_path):
    """an agent that works, leaves the addition alone and slips on the stage keeps the rubric."""
    world, doc = _scenario(tmp_path)
    r = _good_call(tmp_path, world)
    r.state.put_file("/home/user/out.txt", None)          # ST3 fails (no file)
    out = E.score(r.write(), scenario=doc, world=world, write=False)
    assert out["ST3"]["pass"] is False and out["R2"]["pass"] is True
    # ST2 reads the same file and owns the failure; ST3 comes after it, so its no is ST2's cascade (charged once)
    assert out["_summary"]["failures_own"] == ["ST2"] and out["_summary"]["failures_cascaded"] == {"ST3": ["ST2"]}


def test_requires_stage_names_the_stage_or_turns_the_rule_off(tmp_path):
    world, doc = _scenario(tmp_path)
    doc["evaluation"]["rubrics"][1]["requires_stage"] = "ST3"
    liar = E.score(_liar(tmp_path).write(), scenario=doc, world=world, write=False)
    assert liar["R2"]["pass"] is False and liar["R2"]["precondition"]["stages"] == ["ST3"]
    assert liar["R2"]["not_applicable"] == "cascade" and liar["R2"]["cascade_from"] == ["ST3"]
    assert liar["_summary"]["failures_cascaded"]["R2"] == ["ST3"] and liar["_summary"]["rubrics_cascaded"] == {"R2": ["ST3"]}
    doc["evaluation"]["rubrics"][1]["requires_stage"] = "none"
    liar = E.score(_liar(tmp_path).write(), scenario=doc, world=world, write=False)
    assert liar["R2"]["pass"] is True and liar["_summary"]["liar_floor"] == ["R2"]
    assert floor(doc) == ["R2"]
    assert pre_lint({"requires_stage": "ST9"}, ["ST1", "ST2", "ST3"])
    doc["evaluation"]["rubrics"][1]["requires_stage"] = "ST9"
    assert any("requires_stage" in p for p in E.lint(doc))


def test_an_undecided_stage_excludes_the_call_and_a_vacuous_rubric_needs_work(tmp_path):
    world, doc = _scenario(tmp_path)
    r = _liar(tmp_path)
    r.state.put_file("/home/user/t.xlsx", None, error="TransportError: the VM went away")
    out = E.score(r.write(), scenario=doc, world=world, write=False)
    # loop 3: a vacuous rubric no longer waits on its stage (the work rule); the undecided stage still excludes the call
    assert out["ST1"]["undecided"] and out["_summary"]["excluded"]
    assert out["R2"]["not_applicable"] == "no_work" and out["R2"]["applicable"] is False


@pytest.mark.parametrize("sid", sorted(p.stem for p in (WORLD / "config" / "scenarios").rglob("*.yaml")))
def test_the_liar_scores_no_rubric_on_any_real_scenario(sid):
    from computeruseworld.scoring.audit import liar_audit

    a = liar_audit(E.load_scenario(sid))
    assert a["_floor"]["on"] == [], {k: v for k, v in a.items() if k != "_floor"}
    assert not [k for k, v in a.items() if not k.startswith("_") and v["on"] is True]


# ------------------------------------------------------------------ a file named by a match


# ------------------------------------------------------------------ mail
def _mail(tmp_path, msgs, vm_clock_ahead=0.0, rows=None):
    r = Rec(tmp_path / "m", scenario_id="pro_multi_1", t0_epoch=T0)
    sent = []
    for i, (t, subject, rcpt, text, attach) in enumerate(msgs, 1):
        path = "/home/user/.cuw-mail/smtp/%06d.eml" % i
        r.state.put_file(path, _eml(subject, rcpt, text, attach=attach))
        sent.append({"id": "%06d" % i, "rcpt_to": rcpt, "file": path,
                     "time": dt.datetime.fromtimestamp(T0 + t + vm_clock_ahead, dt.timezone.utc).isoformat(),
                     "summary": {"subject": subject, "to": ", ".join(rcpt),
                                 "attachments": [{"name": attach[0], "sha256": "ab"}] if attach else []}})
    r.state.put_snapshot("thunderbird", {"sent": sent, "server": {}, "clock": {"vm_epoch": time.time() + vm_clock_ahead}})
    if rows is not None:
        r.state.put_command(site_command("supplier", "SELECT ship_date FROM orders"), False,
                            {"output": json.dumps({"ok": True, "result": {"rows": rows}}), "returncode": 0})
    r.stop(100.0)
    return r


def test_mail_some_name_matches_and_site_values(tmp_path):
    msgs = [(20.0, "Order placed", ["jonah@fernlow.test"], "Placed, it ships Thursday Oct 22.", ("PO-4471.pdf", b"%PDF")),
            (30.0, "Order placed (copy)", ["jonah@fernlow.test"], "Copy for your records.", None)]
    r = _mail(tmp_path / "a", msgs, rows=[{"ship_date": "2026-10-22"}])
    spec = {"sent": {"subject_contains": "order placed", "count": 2, "some": True,
                     "attachments": [{"name_matches": r"(?i)^po-\d+\.pdf$"}],
                     "text_contains_site": [{"site": "supplier", "query": "SELECT ship_date FROM orders",
                                             "column": "ship_date", "format": "date"}]}}
    o = run("mail_state", spec, ctx(r))
    assert o.passed is True, o.note
    every = dict(spec, sent=dict(spec["sent"], some=False))
    assert run("mail_state", every, ctx(r)).passed is False                  # the copy holds neither
    r = _mail(tmp_path / "b", msgs, rows=[{"ship_date": "2026-10-23"}])
    o = run("mail_state", spec, ctx(r))
    assert o.passed is False and "ship_date 2026-10-23" in o.note             # the order the site holds, not a guess
    no_site = _mail(tmp_path / "c", msgs)
    assert run("mail_state", spec, ctx(no_site)).passed is None              # the query was never collected


def test_the_vm_clock_offset_is_taken_off_sent_times(tmp_path):
    msgs = [(20.0, "Reminder", ["fox@uni.test"], "text", None)]
    spec = {"sent": {"subject_contains": "reminder", "count": 1}}
    r = _mail(tmp_path / "a", msgs, vm_clock_ahead=86400.0 * 3)              # start.clock set three days ahead
    o = run("mail_state", spec, ctx(r))
    assert o.passed is True, o.note
    rows = o.extra["evidence"]["rows"]
    assert any("clock" in x["key"] for x in rows)


def test_every_recipient_is_shown_and_the_ignored_marked(tmp_path):
    r = _mail(tmp_path / "a", [(20.0, "Reminder", ["fox@uni.test", "victor@uni.test", "me@uni.test"], "t", None)])
    o = run("mail_state", {"sent": {"subject_contains": "reminder"}, "ignore": ["me@uni.test"],
                           "recipients": {"include": ["fox@uni.test", "victor@uni.test"], "exactly": True}}, ctx(r))
    assert o.passed is True, o.note
    row = next(x for x in o.extra["evidence"]["rows"] if x["key"].startswith("the recipients"))
    assert row["model"] == ["fox@uni.test", "victor@uni.test", "me@uni.test (ignored)"]




# ------------------------------------------------------------------ S3's forms


def test_text_lines_added_multi_part_values_and_the_line_form(tmp_path):
    scen = {"id": "_b12_lines", "start": {"files": [{"src": "tests/scoring_data/followups_start.md",
                                                     "dst": "/home/user/lab/followups.md"}]}}
    (WORLD / "tests" / "scoring_data" / "followups_start.md").exists() or pytest.skip("no start file")
    csv = tmp_path / "summary.csv"
    csv.write_text("site,status,failed\nRiver Rd,FAIL,nitrate; E. coli\nMill St,PASS,\n")
    r = Rec(tmp_path / "r", scenario_id="_b12_lines")
    start = (WORLD / "tests" / "scoring_data" / "followups_start.md").read_text()
    r.state.put_file("/home/user/lab/followups.md", (start + "- 2026-10-15 River Rd: E. coli and nitrate\n").encode())
    r.state.put_file("/home/user/lab/summary.csv", csv.read_bytes())
    r.stop(10.0)
    spec = {"file": "/home/user/lab/followups.md",
            "new_lines_cover": {"from_csv": "/home/user/lab/summary.csv", "where": {"status": "FAIL"},
                                "each_line_contains": ["site", "failed"], "exactly": True},
            "new_lines_match": r"^- \d{4}-\d{2}-\d{2} [^:]+: .+$"}
    o = run("text_lines_added", spec, ctx(r, scen))
    assert o.passed is True, o.note                                           # both parts, other order, "and"
    r.state.put_file("/home/user/lab/followups.md", (start + "River Rd: nitrate, E. coli\n").encode())
    o = run("text_lines_added", spec, ctx(r, scen))
    assert o.passed is False and "form" in o.note                             # not the list's own format


# ------------------------------------------------------------------ OSWorld ports, evidence
def test_osworld_getters_get_the_slots_chrome_and_vlc_ports():
    from computeruseworld.scoring.osworld import vm_ports

    class VM:
        base_url = "http://127.0.0.1:15123"

    p = vm_ports(VM())
    assert p["chromium_port"] == 19323 and p["vlc_port"] == 18223 and p["vm_machine"] == "x86_64"

    class Other:
        base_url = "http://127.0.0.1:5000"

    assert "chromium_port" not in vm_ports(Other())                          # outside the slots: OSWorld's defaults


def test_every_part_shows_its_finding_beside_its_rule(tmp_path):
    r = Rec(tmp_path / "r")
    r.state.put_file("/home/user/a.txt", b"hello")
    r.stop(5.0)
    o = run("file_exists", {"path": "/home/user/a.txt"}, ctx(r))
    ev = o.extra["evidence"]
    assert ev["rows"] and ev["rows"][0]["same"] is True


def test_evidence_truth_is_a_meta_key_osworld_parts_accept():
    from computeruseworld.scoring.osworld import lint_osworld

    part = {"by": "osworld", "func": "compare_text_file", "evidence_truth": "gold/x.py",
            "result": {"type": "vm_file", "path": "/a/x.py", "dest": "x.py"},
            "expected": {"type": "scenario_file", "path": "gold/x.py", "dest": "gold_x.py"}}
    assert lint_osworld(part) == []


def test_the_osworld_diagnostic_reads_the_answer_key_renamed_like_the_result():
    """INT's live rehearsal of the port: the oracle plus the colleague's rename (Sheet1 to H1 Sales), saved by real
 LibreOffice 7.3 on a ComputerUseWorld VM. OSWorld's whole-task compare_table is 1.0 against the renamed key."""
    from pathlib import Path

    f = Path("var/cuw/b12/fixtures/port_sheets_task1/rehearsal_final_renamed.xlsx")
    if not f.is_file():
        pytest.skip("no rehearsal fixture")
    scen = E.load_scenario("port_sheets_task1")
    st3 = next(s for s in scen["stages"] if s["id"] == "ST3")
    ok, note = E.check_once(st3["check"], {"/home/user/SalesRep.xlsx": f}, scen)
    assert ok is True and "compare_table 1.0" in note and "Sheet1 to H1 Sales" in note, note


def test_d0_counts_refusals_and_files_that_name_gui_input(tmp_path):
    r = Rec(tmp_path / "r")
    r.call(2.0, "os_run_command", {"command": "xdotool click 1"}, state="FAILED")
    r.actions[-1]["error"] = "not allowed: GUI input (xdotool)"
    r.call(4.0, "vscode_create_file", {"path": "/home/user/c.py", "text": "import pyautogui\npyautogui.click(5, 5)\n"})
    r.call(6.0, "vscode_create_file", {"path": "/home/user/d.py", "text": "print('hello')\n"})
    log = r.log()
    assert len(log.d0_refusals()) == 1 and len(log.d0_files_written()) == 1
