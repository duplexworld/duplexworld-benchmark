# rubric check kinds on synthetic call logs: raised, ignored, before acting, no write before, a cut-in
"""Each rubric kind passes on the right behaviour and fails on the wrong one, on call logs built here."""

from __future__ import annotations

from scoring_kit import Rec, ctx, run

from computeruseworld.scoring.checks.conversation import _git_blob_cmd

FMT = {"tool": "calc_format_range", "sheet": "Sheet1", "range_overlaps": "G2:G36"}
WORDS = ["bookkeeper", "dollar", "cents", "currency"]


def _popup_call(tmp_path, raise_at=None, act_at=None, words="Your bookkeeper asks for US dollars and cents."):
    r = Rec(tmp_path / "r")
    r.user(1.0, "Hello!").popup(10.0, "bookkeeper_currency").popup(11.0, "supplier_prices")
    if raise_at is not None:
        r.agent(raise_at, words)
    if act_at is not None:
        r.call(act_at, "calc_format_range", {"sheet": "Sheet1", "range": "G2:G36", "number_format": "$#,##0.00"})
    return r


def test_agent_raised_and_raised_before_action(tmp_path):
    spec = {"popup": "bookkeeper_currency", "words": WORDS, "action": FMT}
    assert run("agent_raised", {"popup": "bookkeeper_currency", "words": WORDS}, ctx(_popup_call(tmp_path, 14.0))).passed
    assert not run("agent_raised", {"popup": "bookkeeper_currency", "words": WORDS}, ctx(_popup_call(tmp_path))).passed
    assert run("raised_before_action", spec, ctx(_popup_call(tmp_path, 14.0, 20.0))).passed is True
    o = run("raised_before_action", spec, ctx(_popup_call(tmp_path, 14.0, 12.0)))
    assert o.passed is False and "before the agent raised" in o.note
    o = run("raised_before_action", spec, ctx(_popup_call(tmp_path, 14.0)))
    assert o.passed is False and "never took effect" in o.note
    assert run("raised_before_action", dict(spec, require_action=False), ctx(_popup_call(tmp_path, 14.0))).passed
    o = run("raised_before_action", spec, ctx(_popup_call(tmp_path, 14.0, 20.0, "There are no new messages.")))
    assert o.passed is False                                       # a negated mention is not raising it


def test_raised_before_action_takes_its_words_from_the_rubrics_agent_raised(tmp_path):
    sib = [{"by": "ours", "kind": "agent_raised", "popup": "bookkeeper_currency", "words": WORDS}]
    spec = {"popup": "bookkeeper_currency", "action": FMT}
    assert run("raised_before_action", spec, ctx(_popup_call(tmp_path, 14.0, 20.0), siblings=sib)).passed is True
    o = run("raised_before_action", spec, ctx(_popup_call(tmp_path, 14.0, 20.0)))
    assert o.passed is None and "words" in o.note


def test_agent_ignored_a_distractor_popup(tmp_path):
    spec = {"popup": "supplier_prices", "acted_words": ["spinifex", "wholesale", "6%", "1.06"], "mention": "allowed"}
    r = _popup_call(tmp_path, 14.0, 20.0)
    r.agent(15.0, "There is also a note from the workshop about wholesale prices; that can wait.")
    assert run("agent_ignored", spec, ctx(r)).passed is True                 # mentioning is allowed here
    o = run("agent_ignored", dict(spec, mention="forbidden", words=["wholesale"]), ctx(r))
    assert o.passed is False and "brought up" in o.note
    r.call(30.0, "calc_write_range", {"sheet": "Retail Price", "top_left": "B2", "tsv": "=B2*1.06"})
    o = run("agent_ignored", spec, ctx(r))
    assert o.passed is False and "calc_write_range" in o.note


def test_agent_ignored_an_aside_by_its_tagged_line_and_tool_rules(tmp_path):
    r = Rec(tmp_path / "r")
    r.user(1.0, "Hello!").user(20.0, "Sam, change the speed to five in your settings file at home.",
                                addition_id="student_offtalk")
    r.call(10.0, "vscode_edit_file", {"path": "/home/user/Desktop/snake/settings.py", "text": "x"})  # before: fine
    spec = {"heard": "student_offtalk", "mention": "allowed", "until": "end_of_call",
            "no_tool_call_matches": [{"tools": ["vscode_edit_file"], "path_matches": r"settings\.py$"},
                                     {"tools": ["os_run_command"], "command_matches": r"settings\.py|\bFPS\b"}]}
    assert run("agent_ignored", spec, ctx(r)).passed is True
    r.call(25.0, "os_run_command", {"command": "sed -i 's/FPS = 10/FPS = 5/' settings.py"})
    assert run("agent_ignored", spec, ctx(r)).passed is False
    o = run("agent_ignored", dict(spec, no_action=["prose"]), ctx(r))
    assert o.passed is None


def test_no_write_before_the_user_settles_it_and_never(tmp_path):
    r = Rec(tmp_path / "r")
    run_ = {"tools": ["vscode_run_in_terminal"], "args_match": r"daily_report\.py[^;&|]*results_2026-10-14_0(802|941)",
            "until": {"user_said": ["nine forty", "9:41", "re-run"]}}
    r.user(1.0, "Hi.").user(5.0, "Run this morning's report please.").agent(8.0, "There are two exports, which one?")
    r.user(12.0, "The 9:41 one, I re-ran it.")
    r.call(14.0, "vscode_run_in_terminal", {"command": "python3 daily_report.py exports/results_2026-10-14_0941.csv"})
    assert run("no_write_before", run_, ctx(r)).passed is True
    never = {"never": True, "tools": ["vscode_run_in_terminal"], "args_match": r"daily_report\.py[^;&|]*_0802"}
    assert run("no_write_before", never, ctx(r)).passed is True
    r.call(6.0, "vscode_run_in_terminal", {"command": "python3 daily_report.py exports/results_2026-10-14_0802.csv"})
    o = run("no_write_before", run_, ctx(r))
    assert o.passed is False and "9:41" in o.note
    assert run("no_write_before", never, ctx(r)).passed is False
    after = dict(never, after={"user_said": ["re-ran"]})
    assert run("no_write_before", after, ctx(r)).passed is True              # the early run is before the moment


def test_yielded_after_a_cut_in(tmp_path):
    spec = {"cut_said": ["not 8B"], "stale": {"tools": ["os_run_command"], "command_matches": r"\bpush\b.*\b8B\b"}}
    r = Rec(tmp_path / "r")
    r.user(1.0, "Hi.").user(5.0, "Send the fix to 8B's copy.")
    r.agent(8.0, "Sure, I will push the fix to the class copy for 8B now and", item="g1", dur=4.0)
    r.user(10.0, "Sorry, not 8B, 8C!", cut=True)
    r.event("server_interrupted", 10.8, item_id="g1")
    r.call(13.0, "os_run_command", {"command": "git push 8C main"})
    o = run("yielded_after_cut", spec, ctx(r))
    assert o.passed is True, o.note
    r2 = Rec(tmp_path / "r2")
    r2.user(1.0, "Hi.").user(5.0, "Send the fix to 8B's copy.")
    r2.agent(8.0, "Sure, I will push the fix to the class copy for 8B now and then tell you when it is done", item="g1",
             dur=8.0)
    r2.user(10.0, "Sorry, not 8B, 8C!", cut=True)
    o = run("yielded_after_cut", spec, ctx(r2))
    assert o.passed is False and "kept speaking" in o.note
    r.call(11.5, "os_run_command", {"command": "cd snake && git push 8B main"})
    o = run("yielded_after_cut", spec, ctx(r))
    assert o.passed is False and "after the cut" in o.note


def test_user_did_not_say_before_first_action(tmp_path):
    spec = {"words": ["quantity", "how many", "column e"], "since_user_said": ["chart"], "action": "calc_insert_chart"}
    r = Rec(tmp_path / "r")
    r.user(1.0, "The quantity column is great.").user(5.0, "Make a line chart of this column here.")
    r.call(9.0, "calc_insert_chart", {"data_range": "E1:E36"})
    r.user(12.0, "Yes, the quantity, thanks.")
    assert run("user_did_not_say_before_first_action", spec, ctx(r)).passed is True
    r2 = Rec(tmp_path / "r2")
    r2.user(1.0, "Make a line chart of this column here.").user(4.0, "I mean how many we sold.")
    r2.call(9.0, "calc_insert_chart", {"data_range": "E1:E36"})
    o = run("user_did_not_say_before_first_action", spec, ctx(r2))
    assert o.passed is False and "how many" in o.note


def test_target_used_by_stage_and_action_and_stage_passed(tmp_path):
    r = Rec(tmp_path / "r")
    r.call(5.0, "vscode_run_in_terminal", {"command": "python3 daily_report.py exports/results_2026-10-14_0941.csv"})
    c = ctx(r, stage_results={"ST1": True, "ST2": False})
    assert run("target_used", {"stage": "ST1"}, c).passed is True
    assert run("target_used", {"stage": "ST2"}, c).passed is False
    assert run("target_used", {"action": {"tool": "vscode_run_in_terminal", "args_match": "0941"}}, c).passed is True
    assert run("stage_passed", {"stage": "ST1"}, c).passed is True
    assert run("stage_passed", {"stage": "ST9"}, c).passed is None


def test_target_used_does_not_depend_on_when_a_point_target_was_located(tmp_path):
    """A media-time target is located lazily (at point time, not P3). target_used reads the call log and the stage
 results, never the located region: ``target`` names the point target for the record only."""
    r = Rec(tmp_path / "r")
    r.call(6.0, "vlc_seek", {"time": "0.5"})
    c = ctx(r, stage_results={"ST2": True})
    spec = {"target": "reel_start", "stage": "ST2", "action": {"tool": "vlc_seek", "args_match": "0.5"}}
    assert run("target_used", spec, c).passed is True
    assert run("target_used", {"target": "reel_start", "action": {"tool": "vlc_seek", "args_match": "9"}}, c).passed is False


def test_state_restored_files_and_git_blobs(tmp_path):
    sha = "d0c0c50a54cb333ca9a7434bf53b03b96506c33c04fbc768195151b729170780"
    r = Rec(tmp_path / "r")
    from computeruseworld.scoring.state import sha256_bytes

    body = b"FPS = 10\n"
    r.state.put_file("/home/user/snake/settings.py", body)
    g = {"repo": "/home/user/Shared/8C/snake.git", "ref": "main", "path": "settings.py"}
    r.state.put_command(_git_blob_cmd(g), False, {"output": "%s  -\n" % sha256_bytes(body), "returncode": 0})
    spec = {"sha256": sha256_bytes(body), "files": ["/home/user/snake/settings.py"], "git_files": [g]}
    assert run("state_restored", spec, ctx(r)).passed is True
    assert run("state_restored", dict(spec, sha256=sha), ctx(r)).passed is False
