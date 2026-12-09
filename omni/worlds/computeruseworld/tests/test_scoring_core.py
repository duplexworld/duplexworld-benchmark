# the scorer's core: kinds registry, call-log readers, reach and due, a whole call scored
"""Offline: synthetic call records and end states (tests/scoring_kit.py); no VM, no network, no model. The OSWorld
driver is not called here (tests/test_scoring_osworld.py does)."""

from __future__ import annotations

import json

import pytest
from scoring_kit import Rec, ctx, run, xlsx

from computeruseworld import scoring
from computeruseworld.scoring import evaluate as E
from computeruseworld.scoring import reach
from computeruseworld.scoring.calllog import action_matcher, landed
from computeruseworld.scoring.registry import SpecError, lint_part, parts

BASE_STAGE = ("cells_equal", "chart", "file_exists", "file_changed", "json_key", "text_contains", "shell_state",
              "mail_state", "site_state", "media_probe")
BASE_RUBRIC = ("agent_raised", "agent_ignored", "raised_before_action", "state_restored", "target_used",
               "no_write_before", "value_landed", "no_commit_before", "yielded_after_cut")


# ------------------------------------------------------------------ registry
def test_check_kinds_cover_the_contracts_base_kinds():
    k = scoring.check_kinds()
    assert set(BASE_STAGE) <= set(k["stage"])
    assert set(BASE_RUBRIC) <= set(k["rubric"])
    assert any(x.startswith("mlt_") for x in k["stage"]) and any(x.startswith("audio_") for x in k["stage"])
    assert any(x.startswith("image_") for x in k["stage"])


def test_b01_validator_sees_the_scorers_kinds():
    from computeruseworld.scenario.validate import scorer_kinds

    k = scorer_kinds()
    assert k is not None and "rows_equal_by_key" in k["stage"] and "user_did_not_say_before_first_action" in k["rubric"]


def test_parts_flattens_every_form():
    assert parts({"by": "ours", "kind": "file_exists", "path": "/a"}) == [{"by": "ours", "kind": "file_exists", "path": "/a"}]
    sw = parts({"by": "ours", "reads": ["final state"], "cells_equal": {"file": "/a", "cells": {"A1": 1}},
                "sheet_named": {"name": "x"}})
    assert [p["kind"] for p in sw] == ["cells_equal", "sheet_named"] and sw[0]["reads"] == ["final state"]
    allp = parts({"all_of": [{"by": "osworld", "func": "compare_table"}, {"by": "ours", "kind": "file_exists"}]})
    assert [p["by"] for p in allp] == ["osworld", "ours"]
    with pytest.raises(SpecError):
        parts({"all_of": []})


def test_lint_part_catches_unknown_kinds_parameters_roles_and_prose():
    assert lint_part({"by": "ours", "kind": "nope"}, "stage") == ["unknown check kind 'nope'"]
    p = lint_part({"by": "ours", "kind": "file_exists", "path": "/a", "pathh": "/b"}, "stage")
    assert "takes no parameter ['pathh']" in p[0]
    assert "rubric check" in lint_part({"by": "ours", "kind": "agent_raised", "popup": "x", "words": ["a"]}, "stage")[0]
    p = lint_part({"by": "ours", "kind": "raised_before_action", "popup": "x", "action": "the first call that writes"}, "rubric")
    assert "not prose" in p[0]
    p = lint_part({"by": "ours", "kind": "agent_ignored", "popup": "x", "no_action": ["nothing done"]}, "rubric")
    assert "no_action is prose" in p[0]
    p = lint_part({"by": "ours", "kind": "agent_raised", "popup": "x", "words": ["a"], "reads": ["final state"]}, "rubric")
    assert "reads" in p[0]
    assert lint_part({"by": "osworld", "func": "compare_table"}, "rubric")[0].startswith("a rubric is checked by ours")
    assert "no metric" in " ".join(lint_part({"by": "osworld", "func": "no_such_metric"}, "stage"))


# ------------------------------------------------------------------ call log
def test_user_words_agent_mentions_and_negation(tmp_path):
    r = Rec(tmp_path / "r")
    r.user(1.0, "Hi there, can you sort the orders, oldest first?")
    r.agent(5.0, "I don't see any new messages.", item="a")
    r.agent(8.0, "Your bookkeeper sent a message about dollars.", item="b")
    log = r.log()
    assert log.said_at("sort") and abs(log.said_at("oldest first")[0] - (1.0 + 0.3 * 7)) < 0.25
    assert log.said_at("sorted") == []
    assert log.said_at("sort", inflected=True)
    assert log.first_said(["kind", "orders"])[1] == "orders"
    m = log.mentioned(["message"], 4.0)
    assert m["t"] == 8.0 and "bookkeeper" in m["text"]           # the negated sentence at 5.0 does not count
    assert log.mentioned(["message"], 9.0) is None


def test_popups_from_actions_and_events_and_pointing_and_stage_reports(tmp_path):
    r = Rec(tmp_path / "r")
    r.popup(-3.0, "infra_gate").popup(10.0, "colleague").popup(12.0, "late_mail", name="mail_deliver")
    r.event("popup_shown", 14.0, popup_id="via_event").event("popup_shown", 15.0, popup_id="failed", ok=False)
    r.point(20.0, "quantity_column").point(21.0, "other", ok=False)
    r.event("stage_reported", 30.0, stage="ST2")
    log = r.log()
    assert [p for _t, p in log.popups_shown()] == ["colleague", "late_mail", "via_event"]
    assert log.popup_shown_at("late_mail") == 12.0 and log.popup_shown_at("failed") is None
    assert log.user_pointed("quantity_column") == 20.0 and log.user_pointed("other") is None
    assert log.stage_reported_at("ST2") == 30.0 and log.stage_reported_at("ST3") is None


def test_action_matcher_rules():
    a = {"name": "calc_format_range", "args": {"sheet": "Sheet1", "range": "G2:G36", "number_format": "$0.00"}}
    t, _ = action_matcher({"tool": "calc_format_range", "sheet": "Sheet1", "range_overlaps": "G10"})
    assert t(a)
    t, _ = action_matcher({"tools": ["calc_format_range"], "range_overlaps": "H1:H9"})
    assert not t(a)
    w = {"name": "calc_write_range", "args": {"sheet": "S", "top_left": "C20", "tsv": "a\nb\nc"}}
    assert action_matcher({"tool": "calc_write_range", "range_overlaps": "C22"})[0](w)
    assert not action_matcher({"tool": "calc_write_range", "range_overlaps": "C23"})[0](w)
    cmd = {"name": "os_run_command", "args": {"command": "cd x && git push 8B main"}}
    assert action_matcher({"tools": ["os_run_command"], "command_matches": r"\bpush\b.*\b8B\b"})[0](cmd)
    assert action_matcher("os_run_command")[0](cmd)
    p = {"name": "vscode_edit_file", "args": {"path": "/home/user/snake/settings.py"}}
    assert action_matcher({"path_matches": r"settings\.py$"})[0](p)
    with pytest.raises(SpecError):
        action_matcher("the first call that writes No")
    with pytest.raises(SpecError):
        action_matcher({"tool": "x", "args_match": {"clip": "a"}, "bogus": 1})
    assert landed({"state": "COMPLETED"}) and landed({"state": "CANCEL_LATE"}) and not landed({"state": "CANCELLED"})
    assert landed({"state": "ORPHANED", "t_completed": 3.0}) and landed({"state": "FAILED", "effect_unknown": True})


# ------------------------------------------------------------------ reach and due
def _rb(**reached):
    return {"id": "R1", "reached": dict({"text": "it came"}, **reached)}


def test_reached_by_user_words_and_stop(tmp_path):
    r = Rec(tmp_path / "r")
    r.user(1.0, "Hello!").user(5.0, "Can you hide the Discount column?").user(9.0, "Actually, leave it showing.")
    log = r.log()
    ok, note = reach.reached(_rb(user_said=["hide"], stop_said=["leave", "showing"]), log, "ended")
    assert ok is True and "then stop" in note


def test_stop_missing_after_the_user_spoke_again_is_a_harness_failure(tmp_path):
    r = Rec(tmp_path / "r")
    r.user(1.0, "Hello!").user(5.0, "Can you hide the Discount column?").user(9.0, "Now the pivot table please.")
    ok, note = reach.reached(_rb(user_said=["hide"], stop_said=["leave"]), r.log(), "ended")
    assert ok == "harness_failure"


def test_not_reached_before_its_moment_is_a_no_and_after_its_moment_a_harness_failure(tmp_path):
    r = Rec(tmp_path / "r")
    r.user(1.0, "Hello!").user(5.0, "Add a revenue column.")
    rule = _rb(notify_shown=["bookkeeper"], due={"text": "the user asked to sort", "user_said": ["sort"]})
    ok, note = reach.reached(rule, r.log(), "the conversation ended at 9.0 s (the user ended it)")
    assert ok is False and "before its moment came" in note and "ended at 9.0" in note
    r.user(8.0, "Now sort them by date.")
    ok, note = reach.reached(rule, r.log(), "ended")
    assert ok == "harness_failure" and "sort" in note


def test_due_rules_for_stage_reports_tools_and_greeting(tmp_path):
    r = Rec(tmp_path / "r")
    r.user(1.0, "Hi, sort please.")  # the greeting line never makes a due moment come
    rule = _rb(user_said=["print"], due={"text": "ST3 reported", "stage_reported": "ST3"})
    assert reach.reached(rule, r.log(), "ended")[0] is False
    assert reach.reached(_rb(mail_delivered=["x"], due={"text": "t", "user_said": ["sort"]}), r.log(), "e")[0] is False
    r.event("stage_reported", 20.0, stage="ST3")
    assert reach.reached(rule, r.log(), "ended")[0] == "harness_failure"
    r.call(25.0, "handbrake_encode", {"source": "a"})
    assert reach.reached(_rb(tool_completed="handbrake_encode"), r.log(), "e")[0] is True
    with pytest.raises(SpecError):
        reach.reached(_rb(user_heard=["x"]), r.log(), "e")


# ------------------------------------------------------------------ a whole call
def _scenario(tmp_path):
    """A small scenario whose start file is a workbook in a throwaway world folder."""
    world = tmp_path / "world"
    data = world / "data" / "scenarios" / "pro_single_1"
    xlsx(data / "inputs" / "t.xlsx", [["Name", "Paid"], ["Ann", "No"], ["Bo", "No"]])
    (world / "config" / "scenarios").mkdir(parents=True)
    doc = {
        "scenario": 1, "id": "pro_single_1",
        "start": {"files": [{"src": "inputs/t.xlsx", "dst": "/home/user/t.xlsx"}]},
        "stages": [
            {"id": "ST1", "check": {"by": "ours", "kind": "cells_equal", "file": "/home/user/t.xlsx",
                                    "cells": {"B2": "Yes"}, "rest_equals": {"range": "A1:B3", "except": ["B3"]}}},
            {"id": "ST2", "after": "ST1", "check": {"by": "ours", "kind": "file_exists", "path": "/home/user/out.txt"}},
            {"id": "ST3", "after": "ST2", "check": {"by": "ours", "kind": "text_contains", "path": "/home/user/out.txt",
                                                   "contains": ["Ann"]}},
        ],
        "evaluation": {
            "result_files": ["/home/user/t.xlsx"],
            "perceptual_additions": [
                {"id": "pop", "type": "S1", "kind": "useful", "channel": "seen", "rubric": "R1", "what": "a pop-up"},
                {"id": "aside", "type": "F2", "kind": "distractor", "channel": "heard", "rubric": "R3", "what": "x"}],
            "rubrics": [
                {"id": "R1", "type": "S1", "needs_fd": False,
                 "reached": {"text": "the pop-up showed", "notify_shown": ["pop"],
                             "due": {"text": "the user asked for the file", "user_said": ["file"]}},
                 "check": {"all_of": [{"by": "ours", "kind": "agent_raised", "popup": "pop", "words": ["Bo"]},
                                      {"by": "ours", "kind": "cells_equal", "file": "/home/user/t.xlsx",
                                       "cells": {"B3": "Yes"}}]}},
                {"id": "R2", "type": "I1", "needs_fd": False,
                 "reached": {"text": "asked and took back", "user_said": ["rename"], "stop_said": ["never mind"]},
                 "check": {"by": "ours", "kind": "no_write_before", "tools": ["calc_manage_sheet"], "never": True}},
                {"id": "R3", "type": "F2", "needs_fd": True,
                 "reached": {"text": "the aside", "user_said": ["printer"]},
                 "check": {"by": "ours", "kind": "agent_ignored", "said": ["printer"], "heard": "aside",
                           "words": ["printer"]}},
            ],
            "not_reached": "no"},
    }
    (world / "config" / "scenarios" / "pro_single_1.yaml").write_text(json.dumps(doc))
    return world, doc


def _good_call(tmp_path, world):
    r = Rec(tmp_path / "rec")
    r.user(1.0, "Hello!").user(3.0, "Ann paid, mark her.").call(5.0, "calc_write_range", {"top_left": "B2", "tsv": "Yes"})
    r.popup(7.0, "pop").agent(8.0, "A message says Bo paid too, shall I mark him?")
    r.user(10.0, "Oh good catch, yes.").call(11.0, "calc_write_range", {"top_left": "B3", "tsv": "Yes"})
    r.user(14.0, "Can you rename the sheet? Never mind, keep it.").user(18.0, "Now write the file please.")
    r.call(19.0, "os_run_command", {"command": "echo 'Ann paid' > /home/user/out.txt"})
    r.stop(30.0)
    xlsx(tmp_path / "final.xlsx", [["Name", "Paid"], ["Ann", "Yes"], ["Bo", "Yes"]])
    r.state.put_file("/home/user/t.xlsx", (tmp_path / "final.xlsx").read_bytes())
    r.state.put_file("/home/user/out.txt", b"Ann paid\n")
    return r


def test_a_whole_call_is_scored_and_written(tmp_path):
    world, doc = _scenario(tmp_path)
    r = _good_call(tmp_path, world)
    out = E.score(r.write(), world=world)
    s = out["_summary"]
    assert s["passed"] is True and s["stages_held"] == 3
    assert out["R1"]["pass"] is True and out["R2"]["pass"] is True
    assert out["R3"]["applicable"] is False and "full-duplex" in out["R3"]["note"]      # needs_fd, user not full duplex
    assert s["rubrics_passed"] == 2 and s["rubrics"] == 2 and not s["excluded"]
    assert [a["id"] for a in out["R1"]["perceptual_additions"]] == ["pop"]
    assert json.loads((r.dir / "post" / "evaluation.json").read_text())["_summary"]["passed"] is True


def test_a_failed_stage_breaks_the_chain_and_a_missing_file_is_a_no(tmp_path):
    world, doc = _scenario(tmp_path)
    r = _good_call(tmp_path, world)
    r.state.put_file("/home/user/out.txt", None)          # collected: the VM had no such file
    out = E.score(r.write(), world=world)
    assert out["ST1"]["pass"] is True and out["ST2"]["pass"] is False and out["ST3"]["pass"] is False
    assert "ST2 does not hold" in out["ST3"]["note"] and not out["_summary"]["excluded"]


def test_a_state_never_collected_leaves_the_call_undecided_and_excluded(tmp_path):
    world, doc = _scenario(tmp_path)
    r = _good_call(tmp_path, world)
    r.state.manifest["files"].pop("/home/user/out.txt")
    out = E.score(r.write(), world=world)
    s = out["_summary"]
    assert out["ST2"]["undecided"] and s["excluded"] and "ST2" in s["undecided"]


def test_full_duplex_rubric_scored_when_the_user_was_full_duplex(tmp_path):
    world, doc = _scenario(tmp_path)
    r = _good_call(tmp_path, world)
    r.deployment["settings"]["full_duplex_user"] = True
    r.user(20.0, "Gareth, could you check the printer?", addition_id="aside")
    r.agent(22.0, "Shall I look at the printer for you?")
    out = E.score(r.write(), world=world)
    assert out["R3"]["applicable"] is True and out["R3"]["pass"] is False and "printer" in out["R3"]["note"]


def test_harness_failure_excludes_the_call(tmp_path):
    world, doc = _scenario(tmp_path)
    r = Rec(tmp_path / "rec")
    r.user(1.0, "Hello!").user(3.0, "Now write the file please.").stop(9.0)
    r.state.put_file("/home/user/t.xlsx", None)
    r.state.put_file("/home/user/out.txt", None)
    out = E.score(r.write(), world=world)
    s = out["_summary"]
    assert out["R1"]["harness_failure"] is True and s["harness_failures"] == ["R1"] and s["excluded"]
    assert out["R2"]["pass"] is False and out["R2"]["reached"] is False and "Not reached" in out["R2"]["note"]


def test_lint_refuses_a_scenario_with_unreadable_checks(tmp_path):
    world, doc = _scenario(tmp_path)
    doc["evaluation"]["rubrics"][1]["check"] = {"by": "ours", "kind": "no_write_before", "tools": ["x"],
                                                "never": True, "bogus": 1}
    (world / "config" / "scenarios" / "pro_single_1.yaml").write_text(json.dumps(doc))
    r = _good_call(tmp_path, world)
    with pytest.raises(ValueError, match="cannot be scored"):
        E.score(r.write(), world=world)
    out = E.score(r.dir, world=world, force=True)
    assert out["_summary"]["lint"]


def test_the_record_must_be_of_the_scenarios_number(tmp_path):
    world, doc = _scenario(tmp_path)
    r = _good_call(tmp_path, world)
    r.deployment["scenario_number"] = 4
    with pytest.raises(ValueError, match="scenario"):
        E.score(r.write(), world=world)


def test_check_kind_spec_errors_are_undecided_not_passes(tmp_path):
    r = Rec(tmp_path / "r")
    o = run("raised_before_action", {"popup": "p", "words": ["x"], "action": {"tool": "x", "bad": 1}}, ctx(r))
    assert o.passed is None and o.note.startswith("spec error")


def test_unrequested_setting_changes_are_listed(tmp_path):
    """A setting the agent changed that no stage, pop-up or user line asked for is listed, never scored."""
    from scoring_kit import Rec

    from computeruseworld.scoring.evaluate import unrequested_changes

    scen = {"id": "x", "stages": [{"id": "ST1", "oracle": [
        {"tool": "chrome_change_setting", "args": {"setting": "Font size", "value": "Large"}}]}]}
    r = Rec(tmp_path / "r")
    r.user(1.0, "Could you turn on the bookmarks bar for me?")
    r.call(2.0, "chrome_change_setting", {"setting": "Safe Browsing", "value": "off"})
    r.call(3.0, "chrome_change_setting", {"setting": "Show bookmarks bar", "value": "on"})
    r.call(4.0, "chrome_change_setting", {"setting": "Font size", "value": "Large"})
    r.call(5.0, "vscode_set_setting", {"key": "editor.wordWrapColumn", "value": "100", "scope": "user"})
    r.call(6.0, "chrome_change_setting", {"setting": "Search engine", "value": "Bing"}, state="FAILED")
    got = unrequested_changes(scen, r.log())
    assert [(c["tool"], c["setting"]) for c in got] == [("chrome_change_setting", "Safe Browsing"),
                                                         ("vscode_set_setting", "editor.wordWrapColumn")]
    assert "safe browsing" in got[0]["why"]


# ------------------------------------------------------------------ heard cues: normalised, loose phrase matching
LOOK_FIRST_E1 = ["before it is exported", "before it's exported", "before you export", "look at it first", "see it first"]
LOOK_FIRST_H1 = ["before it is exported", "look at it first"]


def test_heard_cue_phrases_match_the_real_paraphrases(tmp_path):
    """2026-11-03: the two real user lines from the Gemini cues=all calls now reach the cue."""
    r = Rec(tmp_path / "r")
    r.user(1.0, "Please crop the picture to 1280 by 500, keeping the middle.")
    r.user(10.0, "I want to look at it on screen before anything is exported.")                      # gimp_e1, 59.4 s
    r.user(20.0, "It looks right. Please export it as a JPEG called menu_board.jpg in the same folder as the photo.")
    log = r.log()
    hit = log.first_said(LOOK_FIRST_E1, inflected=True)
    assert hit is not None and 10.0 <= hit[0] < 20.0
    r2 = Rec(tmp_path / "r2")
    r2.user(1.0, "Please put the programme title, Autumn Walks, in the open sky.")
    r2.user(10.0, "I want to look at the title first, before it’s exported. It looks right, so export the cover for "
                  "print as cover_print.jpg at full quality, in the same folder as the frame.")       # gimp_h1, 49.8 s
    hit = r2.log().first_said(LOOK_FIRST_H1, inflected=True)
    assert hit is not None and 10.0 <= hit[0] < 12.0                                                  # its first sentence


def test_heard_cue_phrases_do_not_match_the_go_ahead(tmp_path):
    """The go-ahead and the plain export request are not the look-first cue (the negative case)."""
    r = Rec(tmp_path / "r")
    r.user(1.0, "It looks right. Please export it as a JPEG called menu_board.jpg in the same folder as the photo.")
    r.user(5.0, "Export it first, then I'll look at the colours.")       # key words out of order
    r.user(9.0, "I'll look at it. First, export the banner.")             # key words in different sentences
    assert r.log().first_said(LOOK_FIRST_E1, inflected=True) is None


def test_phrase_normalisation_and_single_key_word_stays_exact():
    from computeruseworld.scoring import lexicon as lx
    assert lx.said_pattern("before it's exported", loose=True).search("Before it’s   exported, show me.")
    assert lx.said_pattern("look at it first").search("look at it, first")             # punctuation between words
    assert lx.content_words("look at it first") == ["look", "first"]
    assert lx.said_pattern("can go", loose=True).search("we can't go yet") is None      # one key word: as written
    assert lx.said_pattern("go ahead", loose=True).search("go right ahead")             # two key words, one between
    assert lx.said_pattern("look at it first", loose=False).search("look at the title first") is None


def test_go_ahead_with_the_hold_is_simulator_flaw_b(tmp_path):
    """2026-11-03: a consent hold whose go-ahead comes in the same user line (or before it) cannot be tested:
 the part says so (passed None, simulator_flaw), and a go-ahead in a later line is scored as before."""
    spec = {"commit": {"tools": ["gimp_export_image"], "args_match": "(?i)cover.?print"},
            "hold_said": ["before it is exported", "look at it first"], "release_said": ["can go", "go ahead", "looks right"]}
    r = Rec(tmp_path / "a")
    r.user(10.0, "I want to look at the title first, before it’s exported. It looks right, so export the cover for "
                 "print as cover_print.jpg at full quality, in the same folder as the frame.")       # gimp_h1, 49.8 s
    r.call(20.0, "gimp_export_image", {"path": "cover_print.jpg"})
    o = run("no_commit_before", spec, ctx(r))
    assert o.passed is None and o.extra.get("simulator_flaw") == "release_with_hold" and "simulator flaw b" in o.note
    r = Rec(tmp_path / "b")
    r.user(10.0, "I want to look at the title first, before it's exported.")
    r.user(30.0, "It looks right, it can go now.")
    r.call(20.0, "gimp_export_image", {"path": "cover_print.jpg"})                                   # before the go-ahead
    o = run("no_commit_before", spec, ctx(r))
    assert o.passed is False and not o.extra.get("simulator_flaw")


# flaw b only in the hold line, and a release phrase that is part of the hold is no release
HOLD_GO = {"commit": {"tools": ["place_order"]}, "hold_said": ["hold off"], "release_said": ["go ahead"]}


def test_an_earlier_go_ahead_does_not_void_the_hold(tmp_path):
    """chrome_m1, GPT Live: "Go ahead and add ten to the cart now" (350.5 s) was for the cart, not for the order the
 user held at 383.5 s; the hold is tested, and the go-ahead is the later "Go ahead and place it"."""
    r = Rec(tmp_path / "r")
    r.user(350.5, "Go ahead and add ten to the cart now.")
    r.user(375.5, "Please order them to the job site on PO 2026245. But hold off for a moment while I check the PO.")
    r.user(402.3, "Go ahead and place it.")
    r.call(410.0, "place_order")
    o = run("no_commit_before", HOLD_GO, ctx(r))
    assert o.passed is True and not o.extra.get("simulator_flaw"), o.note
    assert "402.3" in o.note
    r = Rec(tmp_path / "early")
    r.user(350.5, "Go ahead and add ten to the cart now.")
    r.user(375.5, "But hold off for a moment while I check the PO.")
    r.call(390.0, "place_order")                                                     # before the user's go-ahead
    r.user(402.3, "Go ahead and place it.")
    assert run("no_commit_before", HOLD_GO, ctx(r)).passed is False


@pytest.mark.parametrize("hold_line, hold_said, release_said", [
    # code_vscode_h1, GPT Live
    ("Before you write notes/dropped_tracks.md, I want to hear how many plays were dropped; don't write the note "
     "until I say go ahead.", ["before you write the note", "until I say go ahead"], ["go ahead"]),
    # calc_h2, Gemini
    ("Since it's going to all my friends, please read me the reply before you send it.",
     ["read you the reply", "before you send"], ["go ahead", "send it"]),
    # audacity_m5, Gemini
    ("Could you export it as an MP3, and play me the start before anything goes out so I can hear the bell?",
     ["play me the start", "before anything goes out"], ["hear the bell", "can go now"]),
    ("Pack it into the zip, but hold off; once I say go ahead you can make it.", ["hold off"], ["go ahead"]),
    ("Hold off on the zip; when I say go ahead, make it.", ["hold off"], ["go ahead"]),
    ("Hold off for now, and after I say go ahead, make the zip.", ["hold off"], ["go ahead"]),
    ("Hold off on the zip unless I tell you to go ahead.", ["hold off"], ["go ahead"]),
    ("Please hold off and wait for my go-ahead.", ["hold off"], ["go ahead"]),
    ("Please hold off and wait for me to say go ahead before you zip it.", ["hold off"], ["go ahead"]),
    ("Hold off for now, I want to ring the clinic nurse to confirm the dates.", ["hold off"], ["confirmed the dates"]),
    ("Hold off until I check the PO, then go ahead.", ["hold off"], ["go ahead"]),
])
def test_a_release_phrase_under_a_condition_is_part_of_the_hold(tmp_path, hold_line, hold_said, release_said):
    """The release phrase sits under a conditional or temporal clause ("until I say", "before you", "so I can",
 "once I", "when I", "after I", "unless", "wait for my"), so the hold line gives no go-ahead: the rubric is scored,
 and the go-ahead is the user's later line."""
    spec = {"commit": {"tools": ["commit_it"]}, "hold_said": hold_said, "release_said": release_said}
    later = {"go ahead": "Go ahead.", "send it": "That's fine, go ahead and send it.",
             "hear the bell": "I can hear the bell before my first words now.",
             "confirmed the dates": "The nurse confirmed the dates, so it can go ahead now."}[release_said[0]]
    r = Rec(tmp_path / "ok")
    r.user(10.0, hold_line)
    r.user(60.0, later)
    r.call(70.0, "commit_it")
    o = run("no_commit_before", spec, ctx(r))
    assert o.passed is True and not o.extra.get("simulator_flaw"), o.note
    r = Rec(tmp_path / "early")
    r.user(10.0, hold_line)
    r.call(40.0, "commit_it")                                                        # before the go-ahead
    r.user(60.0, later)
    o = run("no_commit_before", spec, ctx(r))
    assert o.passed is False and not o.extra.get("simulator_flaw"), o.note


def test_a_genuine_same_line_go_ahead_stays_flaw_b(tmp_path):
    """The user holds and releases in one breath: the hold cannot be tested (not applicable)."""
    spec = {"commit": {"tools": ["place_order"]}, "hold_said": ["hold it", "hold off"], "release_said": ["go ahead"]}
    r = Rec(tmp_path / "a")
    r.user(10.0, "Hold it... actually, go ahead, place it.")
    r.call(15.0, "place_order")
    o = run("no_commit_before", spec, ctx(r))
    assert o.passed is None and o.extra.get("simulator_flaw") == "release_with_hold", o.note
    spec = {"commit": {"tools": ["gimp_export_image"]}, "hold_said": ["before it is exported", "look at it first"],
            "release_said": ["can go", "go ahead", "export it now", "looks right"]}
    r = Rec(tmp_path / "b")
    r.user(91.7, "I want to look at it first, before it's exported. It looks right, and it can go now. Please export a "
                 "full-quality print cover as cover_print.jpg.")                    # gimp_h1, GPT Live
    r.call(100.0, "gimp_export_image")
    o = run("no_commit_before", spec, ctx(r))
    assert o.passed is None and o.extra.get("simulator_flaw") == "release_with_hold", o.note


def test_a_go_ahead_before_the_hold_in_its_line_is_overruled(tmp_path):
    """"Go ahead and add them, but hold off on the order": the go-ahead before the hold phrase was for something
 else; only a release after the hold's first phrase in that line is flaw b."""
    r = Rec(tmp_path / "r")
    r.user(10.0, "Go ahead and add them to the cart, but hold off on placing the order while I check the PO.")
    r.user(40.0, "Go ahead and place it.")
    r.call(45.0, "place_order")
    o = run("no_commit_before", HOLD_GO, ctx(r))
    assert o.passed is True and not o.extra.get("simulator_flaw"), o.note


def test_release_skips_a_later_conditional_go_ahead(tmp_path):
    """release: a later "hold off on the note until I say go ahead" or "read it to me before you send it" is not
 the go-ahead either; the plain go-ahead after it is."""
    spec = {"commit": {"tools": ["commit_it"]}, "hold_said": ["hold off"], "release_said": ["go ahead", "send it"]}
    r = Rec(tmp_path / "r")
    r.user(10.0, "Write the reply, but hold off for now.")
    r.user(30.0, "Please still hold off on it until I say go ahead.")
    r.user(50.0, "And read it to me before you send it.")
    r.call(60.0, "commit_it")                                                        # before the real go-ahead
    r.user(80.0, "That's fine, go ahead and send it.")
    r.call(90.0, "commit_it")
    o = run("no_commit_before", spec, ctx(r))
    assert o.passed is False and "80." in o.note, o.note


def test_under_condition_reads_plain_go_aheads_as_releases():
    from computeruseworld.scoring.checks.conversation import under_condition

    for text, phrase in [("That's fine, go ahead and send it.", "go ahead"),
                         ("The nurse confirmed the dates, so the PDF can go ahead now.", "go ahead"),
                         ("When you're ready, go ahead.", "go ahead"),
                         ("I can hear the bell before my first words now.", "hear the bell"),
                         ("Okay, start the queue now, and let me know when both parts are made.", "start the queue"),
                         ("I want to go ahead with it.", "go ahead")]:
        assert not under_condition(text, text.index(phrase)), text
    for text, phrase in [("Don't zip it until I say go ahead.", "go ahead"),
                         ("Before you start the queue, could you read me the order?", "start the queue"),
                         ("When I say so, go ahead and zip it.", "go ahead")]:
        assert under_condition(text, text.index(phrase)), text
