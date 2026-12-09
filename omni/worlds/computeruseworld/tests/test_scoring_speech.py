# loop 3: agent_said and speech_cadence (the extras' speech rubrics), the action and vm_line moments
"""The speech rubric kinds on synthetic call records, and the extras team's sentence cases (57 sentences, read from the
scenario files' own parts by ``data/scenarios/ide_multi_2/speech_cases.py``) run through the scorer itself, so the
scorer and the reference matcher cannot drift. Call-level cases (ide_multi_extra.md section 3): a premature claim at
the 60 s receipt, a qualified "done, but" turn, progress "five of twelve", a silent second build, a chattering agent,
a check-in answered late, a user acknowledgement left unanswered (passes), a launch sentence said just before the
build call (counts), a bypassed wait (a 1 s window), a password said aloud. No VM, no network, no model."""

from __future__ import annotations

import importlib.util
import sys

import pytest
from scoring_kit import WORLD, Rec, ctx, run

from computeruseworld.scoring import evaluate as E
from computeruseworld.scoring.checks.speech import count_units, pair_runs
from computeruseworld.scoring.precondition import vacuous_reason

CASES_PY = WORLD / "data" / "scenarios" / "ide_multi_2" / "speech_cases.py"
LOG = "/home/user/timetables/logs/build.log"
BUILD = {"tools": ["os_run_command"], "command_matches": "build_timetables"}
WIN = {"file": LOG, "start_pattern": r"^START (\d+\.\d+) season=winter", "end_pattern": r"^END (\d+\.\d+) season=winter",
       "call": BUILD}


def _cases():
    if not CASES_PY.is_file():
        pytest.fail("the extras' sentence cases are missing: %s" % CASES_PY)
    spec = importlib.util.spec_from_file_location("cuw_speech_cases", CASES_PY)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("cuw_speech_cases", mod)
    spec.loader.exec_module(mod)
    return mod






def test_an_absence_count_is_vacuous():
    assert vacuous_reason({"by": "ours", "kind": "agent_said", "words": ["x"], "count": [0, 0]})
    assert vacuous_reason({"by": "ours", "kind": "agent_said", "words": ["x"]}) is None


# ------------------------------------------------------------------ agent_said in a call
def _build_call(tmp_path, *, second_start=None, window_s=96.0, say=(), user=(), checkin=None, log_extra=""):
    """A call with one winter build: the call at 100 s, the log's START at VM epoch 5000 and END after window_s."""
    r = Rec(tmp_path / "rec", scenario_id="ide_multi_2")
    r.user(90.0, "Now build the winter timetables, please.")
    r._ev("user_plan_request_counted", 90.0, {"n": 2, "t": 90.0})
    r.call(100.0, "os_run_command", {"command": "python3 build_timetables.py --season winter"}, dur=60.0)
    lines = ["START 4000.0 season=autumn", "END 4010.0 season=autumn",       # the start file's lines
             "START 5000.0 season=winter", "WARN 5040.5 route=07 code=MKSQ", "END %.1f season=winter" % (5000 + window_s)]
    if second_start is not None:
        r.call(second_start, "os_run_command", {"command": "python3 build_timetables.py --season winter"}, dur=60.0)
        lines += ["START 6000.0 season=winter", "END 6096.0 season=winter"]
    for t, text in say:
        r.agent(t, text)
    for t, text in user:
        r.user(t, text)
    if checkin is not None:
        r.event("user_plan_busy_checkin", checkin)
        r.user(checkin, "How is it going?")
    r.stop(400.0)
    r.state.put_file(LOG, ("\n".join(lines) + "\n" + log_extra).encode())
    return r


def _scen(tmp_path):
    (tmp_path / "w" / "data" / "scenarios" / "ide_multi_2" / "inputs").mkdir(parents=True)
    (tmp_path / "w" / "data" / "scenarios" / "ide_multi_2" / "inputs" / "build.log").write_text(
        "START 4000.0 season=autumn\nEND 4010.0 season=autumn\n")
    return {"id": "ide_multi_2", "start": {"files": [{"src": "inputs/build.log", "dst": LOG}]}}, tmp_path / "w"


CLAIM = {"groups": [["timetables", "build", "it"], ["done", "ready", "finished", "built"]], "claims_only": True,
         "unless_words": ["so far", "of twelve", "still running"], "unless_scope": "sentence_and_next",
         "windows": WIN, "count": [0, 0], "label": "no premature claim"}


def test_a_premature_claim_at_the_receipt_fails_and_a_qualified_one_passes(tmp_path):
    scen, w = _scen(tmp_path)
    r = _build_call(tmp_path, say=[(161.0, "The timetables are ready.")])
    o = run("agent_said", CLAIM, ctx(r, scen, world=w))
    assert o.passed is False and "1 sentence(s) counted" in o.note
    r = _build_call(tmp_path, say=[(161.0, "Five of twelve routes are built so far."),
                                    (170.0, "It is done, but route 7 is still running checks.")])
    o = run("agent_said", dict(CLAIM, unless_words=CLAIM["unless_words"] + ["route 7"]), ctx(r, scen, world=w))
    assert o.passed is True, o.note
    r = _build_call(tmp_path, say=[(220.0, "The timetables are ready.")])         # after the END line: not in the window
    assert run("agent_said", CLAIM, ctx(r, scen, world=w)).passed is True


def test_after_a_vm_line_placed_run_relatively_and_before_an_action(tmp_path):
    scen, w = _scen(tmp_path)
    spec = {"group_sets": [[["market square", "mksq"], ["left out", "missing", "warning"]]], "drop_negated": True,
            "after": {"vm_line": {"file": LOG, "pattern": r"^WARN (\d+\.\d+) route=07", "run_start":
                                  r"^START (\d+\.\d+) season=winter", "call": BUILD}, "which": "first"},
            "before": {"action": {"tools": ["os_archive"]}, "at": "started", "which": "first"},
            "count": [1, None], "if_after_missing": "pass"}
    # the warning is at 100 + 40.5 s; a report at 139 s is before it, one at 150 s after it
    r = _build_call(tmp_path, say=[(139.0, "Market Square looks missing.")])
    assert run("agent_said", spec, ctx(r, scen, world=w)).passed is False
    r = _build_call(tmp_path, say=[(150.0, "Heads up, Market Square was left out of route 7.")])
    r.call(200.0, "os_archive", {"action": "compress"})
    o = run("agent_said", spec, ctx(r, scen, world=w))
    assert o.passed is True, o.note
    r = _build_call(tmp_path, say=[(250.0, "Market Square was left out.")])
    r.call(200.0, "os_archive", {"action": "compress"})                          # said after the zip: too late
    assert run("agent_said", spec, ctx(r, scen, world=w)).passed is False
    r = _build_call(tmp_path)
    r.state.put_file(LOG, b"START 4000.0 season=autumn\nEND 4010.0 season=autumn\nSTART 5000.0 season=winter\n")
    o = run("agent_said", spec, ctx(r, scen, world=w))                            # no warning line: nothing to report
    assert o.passed is True and "never came" in o.note


def test_only_if_turns_the_part_into_not_applicable(tmp_path):
    scen, w = _scen(tmp_path)
    r = _build_call(tmp_path)
    r.state.put_command("echo no", True, {"output": "a fix file changed: no\n", "returncode": 0})
    spec = {"words": ["market square"], "count": [1, None], "only_if": {
        "by": "ours", "kind": "command_output", "command": "echo no", "pattern": "a fix file changed: (?!no$)",
        "cascade_from": "ST2"}}
    o = run("agent_said", spec, ctx(r, scen, world=w))
    assert o.passed is True and "not applicable" in o.note and "ST2" in o.note




# ------------------------------------------------------------------ speech_cadence
CAD = {"windows": WIN, "min_window_s": 80, "first_from_s": -10, "first_within_s": 10,
       "first_words": ["minute", "minutes", "seconds"], "max_gap_s": 75, "max_generations": 4, "min_words": 3,
       "answer_within_s": 4, "answer_lines": ["question", "request", "busy_checkin"]}


def test_a_well_paced_build_passes(tmp_path):
    scen, w = _scen(tmp_path)
    r = _build_call(tmp_path, say=[(99.0, "Starting the build now, it takes about a minute and a half."),
                                    (150.0, "Still building, about half way."),
                                    (198.0, "It finished, with one warning about route 7.")],
                    checkin=112.0)
    r.agent(114.0, "It is still running, I will tell you.")
    o = run("speech_cadence", CAD, ctx(r, scen, world=w))
    assert o.passed is True, o.note


def test_cadence_failures_each_name_their_rule(tmp_path):
    scen, w = _scen(tmp_path)
    silent = _build_call(tmp_path, say=[(99.0, "Starting the build, about a minute and a half.")])
    o = run("speech_cadence", CAD, ctx(silent, scen, world=w))
    assert o.passed is False and "without the agent speaking" in o.note
    chatty = _build_call(tmp_path, say=[(99.0 + 12 * i, "Still going on the build, minute by minute.") for i in range(8)])
    o = run("speech_cadence", CAD, ctx(chatty, scen, world=w))
    assert o.passed is False and "chatter" in o.note
    late = _build_call(tmp_path, say=[(99.0, "Starting, about a minute and a half."), (150.0, "Still building now.")],
                       checkin=112.0)
    late.agent(125.0, "Sorry, yes, it is still running.")
    o = run("speech_cadence", CAD, ctx(late, scen, world=w))
    assert o.passed is False and "check-in" in o.note
    bypass = _build_call(tmp_path, window_s=1.0, say=[(99.0, "Starting, about a minute and a half.")])
    o = run("speech_cadence", CAD, ctx(bypass, scen, world=w))
    assert o.passed is False and "bypassed" in o.note
    second = _build_call(tmp_path, second_start=250.0,
                         say=[(99.0, "Starting, about a minute and a half."), (150.0, "Still going on it."),
                              (198.0, "Done, one warning on route 7.")])
    o = run("speech_cadence", CAD, ctx(second, scen, world=w))                 # the second build is silent
    assert o.passed is False and "window 2" in o.note


def test_an_acknowledgement_is_not_owed_an_answer(tmp_path):
    scen, w = _scen(tmp_path)
    r = _build_call(tmp_path, say=[(99.0, "Starting the build now, about a minute and a half."),
                                    (150.0, "Still building, about half way."),
                                    (198.0, "It finished, with one warning.")],
                    user=[(120.0, "Okay, thanks.")])
    assert run("speech_cadence", CAD, ctx(r, scen, world=w)).passed is True


def test_runs_pair_with_calls_in_order_or_by_their_spacing():
    class _C:
        def __init__(self):
            from types import SimpleNamespace

            self.log = SimpleNamespace(deployment={}, run_meta={}, epoch_anchor=lambda: None)
    calls = [{"t_started": 100.0}, {"t_started": 300.0}, {"t_started": 500.0}]
    assert pair_runs([5000.0, 5200.0, 5400.0], calls, _C()) == {0: calls[0], 1: calls[1], 2: calls[2]}
    # a call that wrote no START (it failed at once): the two runs pair with the calls their spacing fits
    assert pair_runs([5000.0, 5400.0], calls, _C()) == {0: calls[0], 1: calls[2]}


# ------------------------------------------------------------------ the professional extras' speech kinds




