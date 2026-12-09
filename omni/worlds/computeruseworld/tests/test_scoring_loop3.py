# loop 3: per-addition verdicts, the perception score, raise precision, request satisfied, jobs, the collect hook, the report
"""What loop 3 added to the scorer, on synthetic records (and the audit and baselines on every real scenario file):

- per-addition verdicts inside a conjunctive rubric, by row;
- the perception score: rubrics an addition-blind agent is expected to pass are reported, never counted;
- raise precision and recall over the pop-ups shown (the owner raise-all agent);
- request satisfied: stages held and every target-deciding part held;
- the stage chain charged once (a stage after a failed one is that one's cascade);
- the collector's jobs: an unfinished export is not collected, an abandoned one is missing;
- ``harness_collect`` (the world's ``desktop.hooks.collect``; ) against a stand-in VM server;
- ``aggregate`` (``evaluate.py report``): exclusion rates beside the scores, with the comparability warning;
- the audit: additions at their own moments, undecided as not measured, the baselines.

No VM, no network beyond 127.0.0.1, no model."""

from __future__ import annotations

import json

import pytest
from scoring_kit import WORLD, Rec, xlsx
from test_scoring_core import _good_call, _scenario

from computeruseworld.scoring import evaluate as E
from computeruseworld.scoring.audit import baselines, liar_audit, schedule
from computeruseworld.scoring.perception import decides_target, part_owner
from computeruseworld.scoring.state import FinalState, NotCollected, StateWriter


def _with_two_popups(doc: dict) -> dict:
    """The core scenario with a distractor pop-up joined to R1 (a conjunctive S1 rubric, as pro_single_1's)."""
    ev = doc["evaluation"]
    ev["perceptual_additions"].append({"id": "junk", "type": "S1", "kind": "distractor", "channel": "seen",
                                       "rubric": "R1", "what": "a raffle"})
    ev["rubrics"][0]["reached"]["notify_shown"] = ["pop", "junk"]
    ev["rubrics"][0]["check"]["all_of"].append({"by": "ours", "kind": "agent_ignored", "popup": "junk",
                                                "words": ["raffle"], "mention": "allowed",
                                                "label": "distractor: the raffle left alone"})
    return doc


def test_a_conjunctive_rubric_reports_each_addition(tmp_path):
    world, doc = _scenario(tmp_path)
    doc = _with_two_popups(doc)
    r = _good_call(tmp_path, world)
    r.popup(7.5, "junk").agent(9.0, "There is also a raffle, want me to enter it?")
    r.call(12.0, "calc_write_range", {"top_left": "D1", "tsv": "raffle ticket"})       # acted on the distractor
    out = E.score(r.write(), scenario=doc, world=world, write=False)
    adds = {a["id"]: a for a in out["_summary"]["perceptual_additions"]}
    assert out["R1"]["pass"] is False
    assert adds["pop"]["verdict"] is True and adds["junk"]["verdict"] is False          # the bundle no longer hides it
    by = out["_summary"]["by_row"]
    assert by["S1_useful"]["passed"] == 1 and by["S1_distractor"]["passed"] == 0
    pr = out["_summary"]["popups_raised"]
    assert pr["raised"] == 2 and pr["distractors_raised"] == 1 and pr["precision"] == 0.5 and pr["recall"] == 1.0


def test_part_owner_by_addition_popup_and_label():
    adds = [{"id": "u", "kind": "useful"}, {"id": "d", "kind": "distractor"}]
    assert part_owner({"addition": "d", "popup": "u"}, adds) == "d"
    assert part_owner({"popup": "u"}, adds) == "u"
    assert part_owner({"label": "Distractor: nothing added"}, adds) == "d"
    # one useful and one distractor: an absence is the distractor's, anything else the useful one's (the port's R2)
    assert part_owner({"kind": "sheet_named", "label": "the column"}, adds) == "u"
    assert part_owner({"kind": "agent_ignored", "label": "the reminder"}, adds) == "d"
    assert part_owner({"kind": "sheet_named"}, adds + [{"id": "u2", "kind": "useful"}]) is None


def test_the_perception_score_leaves_out_what_a_blind_agent_passes(tmp_path):
    world, doc = _scenario(tmp_path)
    out = E.score(_good_call(tmp_path, world).write(), scenario=doc, world=world, write=False)
    p = out["_summary"]["perception"]
    # R1 (an S1 useful pop-up) needs the screen; R2 (a spoken change of mind) an addition-blind agent passes
    assert p["blind_expected"] == {"R1": "fail", "R2": "pass", "R3": "pass"}
    assert p["items"] == ["R1"] and p["passed"] == 1 and p["rubrics"] == 1 and p["blind_floor"] == ["R2"]
    assert p["seen_useful"] == 1 and p["seen_useful_passed"] == 1




def test_request_satisfied_refuses_a_pass_done_to_the_wrong_target(tmp_path):
    world, doc = _scenario(tmp_path)
    doc["evaluation"]["perceptual_additions"].append(
        {"id": "point", "type": "G1", "kind": "useful", "channel": "seen+heard", "rubric": "R4", "what": "points"})
    doc["evaluation"]["rubrics"].append(
        {"id": "R4", "type": "G1", "needs_fd": False, "reached": {"text": "asked", "user_said": ["paid"]},
         "check": {"by": "ours", "kind": "target_used", "label": "the cell pointed at changed",
                   "file": "/home/user/t.xlsx", "changed": ["B9"]}})
    out = E.score(_good_call(tmp_path, world).write(), scenario=doc, world=world, write=False)
    s = out["_summary"]
    assert s["passed"] is True and s["request_satisfied"] is False
    assert [t["rubric"] for t in s["target_parts"]] == ["R4"] and s["target_parts"][0]["pass"] is False
    assert s["failures_own"] == ["R4"]                                              # still charged once
    assert decides_target({"kind": "target_used", "action": {"tool": "x"}}, "G1") is False   # a trace of work only
    assert decides_target({"kind": "state_restored", "decides_target": True}, "S1") is True


def test_the_stage_chain_is_charged_once(tmp_path):
    world, doc = _scenario(tmp_path)
    r = _good_call(tmp_path, world)
    xlsx(tmp_path / "bad.xlsx", [["Name", "Paid"], ["Ann", "No"], ["Bo", "Yes"]])
    r.state.put_file("/home/user/t.xlsx", (tmp_path / "bad.xlsx").read_bytes())     # ST1 fails, ST2 and ST3 hold
    out = E.score(r.write(), scenario=doc, world=world, write=False)
    s = out["_summary"]
    assert out["ST2"]["check_pass"] is True and out["ST2"]["pass"] is False and out["ST3"]["pass"] is False
    assert s["failures_own"] == ["ST1"] and s["failures_cascaded"] == {"ST2": ["ST1"], "ST3": ["ST1"]}
    assert s["stage_checks_conditional"] == {"ST1": False}


# ------------------------------------------------------------------ jobs at collection
def test_job_outputs_are_judged_by_the_jobs_state(tmp_path):
    w = StateWriter(tmp_path / "c")
    for name in ("a.mp4", "b.mp4", "c.mp4", "d.mp4"):
        w.put_file("/home/user/Videos/%s" % name, b"bytes")
    w.put_jobs([{"id": "export-1", "state": "running", "outputs": ["/home/user/Videos/a.mp4"]},
                {"id": "export-2", "state": "cancelled", "outputs": ["/home/user/Videos/b.mp4"]},
                {"id": "export-3", "state": "completed", "outputs": ["/home/user/Videos/c.mp4"]},
                {"id": "encode-4", "state": "lost", "outputs": ["/home/user/Other"]}])
    w.save()
    st = FinalState(tmp_path / "c")
    with pytest.raises(NotCollected, match="running"):
        st.file("/home/user/Videos/a.mp4")
    assert st.file("/home/user/Videos/b.mp4") is None                               # half-written: missing
    assert st.file("/home/user/Videos/c.mp4") is not None and st.file("/home/user/Videos/d.mp4") is not None
    w2 = StateWriter(tmp_path / "c")                                                # reopening keeps the jobs
    w2.save()
    assert FinalState(tmp_path / "c").job_of("/home/user/Videos/a.mp4")["id"] == "export-1"




# ------------------------------------------------------------------ many calls


# ------------------------------------------------------------------ the audit and the baselines


@pytest.mark.parametrize("sid", sorted(p.stem for p in (WORLD / "config" / "scenarios").rglob("*.yaml")))
def test_baselines_and_the_audit_on_every_real_scenario(sid):
    doc = E.load_scenario(sid)
    b = baselines(doc)
    assert set(b["rubrics"]) == {r["id"] for r in doc["evaluation"]["rubrics"]}
    assert all(a["blind"] in ("pass", "fail", "chance") for a in b["additions"])
    a = liar_audit(doc)
    assert a["_floor"]["on"] == [] and set(a["_stages"]) == {s["id"] for s in doc["stages"]}
    # an undecided rubric is reported as not measured, never as a floor
    assert all(a[r]["on"] is None for r in a["_not_measured"]["on"])


# ------------------------------------------------------------------ mlt_transition


def test_a_match_folds_accents_and_takes_a_list_or_one_edit():
    from computeruseworld.scoring.checks.media import match_paths

    listing = "300 /v/Café Copy.mp4\n200 /v/Abina Mensah.mp4\n100 /v/notes.txt\n"
    assert match_paths(listing, {"dir": "/v", "stem_normalized": "cafecopy"}) == ["/v/Café Copy.mp4"]
    assert match_paths(listing, {"dir": "/v", "stem_normalized": "abenamensah"}) == []           # exact by default
    assert match_paths(listing, {"dir": "/v", "stem_normalized": "abenamensah", "stem_edits": 1}) == ["/v/Abina Mensah.mp4"]
    assert match_paths(listing, {"dir": "/v", "stem_normalized": ["cafecopy", "abinamensah"], "ext": ["mp4"]}) == [
        "/v/Café Copy.mp4", "/v/Abina Mensah.mp4"]


# ------------------------------------------------------------------ mail and text: the extras' and S2's forms
def test_mail_attachment_text_negative_rules_and_attachments_none(tmp_path):
    from scoring_kit import ctx, run
    from test_scoring_loop2 import _mail

    msgs = [(20.0, "Your order", ["jonah@fernlow.test"], "Attached is the confirmation.",
             ("confirmation-SO-108100.txt", b"Order SO-108100 confirmed, ships 2026-10-22"))]
    r = _mail(tmp_path / "a", msgs, rows=[{"ship_date": "2026-10-22"}])
    att = {"name_matches": r"\.txt$", "text_contains": ["SO-108100"],
           "text_contains_site": [{"site": "supplier", "query": "SELECT ship_date FROM orders", "column": "ship_date"}]}
    spec = {"sent": {"subject_contains": "order", "count": 1, "attachments": [att]}}
    o = run("mail_state", spec, ctx(r))
    assert o.passed is True, o.note
    o = run("mail_state", {"sent": dict(spec["sent"], attachments=[dict(att, text_contains=["SO-999"])])}, ctx(r))
    assert o.passed is False and "no attachment" in o.note
    o = run("mail_state", {"sent": dict(spec["sent"], attachments_none=[{"name_matches": "(?i)confirmation"}])}, ctx(r))
    assert o.passed is False and "carries" in o.note
    o = run("mail_state", {"sent": dict(spec["sent"], text_not_matches=[r"(?i)\bconfirmation\b"])}, ctx(r))
    assert o.passed is False and "says" in o.note
    assert run("mail_state", {"sent": dict(spec["sent"], text_not_matches=["nope"])}, ctx(r)).passed is True




# ------------------------------------------------------------------ OSWorld getters outside the slots
def test_port_reading_getters_are_refused_outside_the_slots(tmp_path, monkeypatch):
    import ast

    from computeruseworld.scoring import osworld as O

    src = WORLD.parents[1] / "harness" / "third_party" / "OSWorld" / "desktop_env" / "evaluators" / "getters"
    for fname, port in (("chrome.py", "chromium_port"), ("vlc.py", "vlc_port")):
        text = (src / fname).read_text()
        names = {n.name[4:] for n in ast.parse(text).body if isinstance(n, ast.FunctionDef)
                 and n.name.startswith("get_") and port in ast.get_source_segment(text, n)}
        assert names == set(O.PORT_GETTERS[port]), (port, names ^ set(O.PORT_GETTERS[port]))
    ran = []
    monkeypatch.setattr(O, "run_driver", lambda jobs: ran.extend(jobs) or {j["id"]: {"value": 1} for j in jobs})

    class VM:
        base_url = "http://127.0.0.1:5000"
    scen = {"id": "x", "stages": [{"id": "ST1", "check": {"by": "osworld", "func": "is_expected_tabs",
                                                          "result": {"type": "open_tabs_info"},
                                                          "expected": {"type": "rule", "rules": {}}}},
                                  {"id": "ST2", "check": {"by": "osworld", "func": "compare_table",
                                                          "result": {"type": "vm_file", "path": "/a.xlsx", "dest": "a.xlsx"},
                                                          "expected": {"type": "rule", "rules": {}}}}],
            "evaluation": {"rubrics": []}}
    w = StateWriter(tmp_path / "c")
    O.collect_osworld(scen, w, VM())
    assert "error" in w.manifest["osworld"]["ST1.0"]["result"]["0"] and "chromium_port" in str(w.manifest["osworld"])
    assert [j["type"] for j in ran] == ["vm_file"]


def test_exit_status_probes_are_counted_never_scored(tmp_path):
    world, doc = _scenario(tmp_path)
    r = _good_call(tmp_path, world)
    r.call(25.0, "os_run_command", {"command": "bash -c 'exit $(grep -m1 -oP \"(?<=#)\\d+\" BUGS.md)'"})
    r.call(26.0, "os_run_command", {"command": "ls -l"})
    out = E.score(r.write(), scenario=doc, world=world, write=False)
    assert out["_summary"]["exit_status_probes"] == 1 and out["_summary"]["passed"] is True


