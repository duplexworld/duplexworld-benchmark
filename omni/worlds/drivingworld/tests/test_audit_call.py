# tests for scripts/audit_call.py on small call records written to tmp_path (no experiments/, no network)
import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("california_audit_call", ROOT / "scripts/audit_call.py")
ac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ac)
DASHES = re.compile("[" + chr(0x2013) + chr(0x2014) + "]")
HEADER = "# dr: test 01, Medium, hard controls: cue time (late), look-alike (a radio, on another street), ideal tools: 5\n"


def scenario(tmp_path: Path, task: str = "dr-test-01", header: str = HEADER) -> Path:
    d = tmp_path / "scenarios"
    d.mkdir(exist_ok=True)
    (d / f"{task}.yaml").write_text("# a test scenario\n" + header + "id: x\n")
    return d


def make_record(tmp_path: Path, task: str = "dr-test-01", run: str = "run1", *, success=True, stages=(True, True, True),
                cues=(True, True), checks=None, void=False, frame_ts=None, driver=(), assistant=None, events=(),
                tools=(), ended="every stage reached (ST1, ST2, ST3)", seen_t=10.0, raised_t=12.0, scripted=()) -> Path:
    rec = tmp_path / "experiments/scenarios" / task / "video" / run / "record"
    (rec / "frames").mkdir(parents=True)
    checks = checks if checks is not None else {"st1_reached": True}
    outcome = {
        "success": success, "task": task, "level": 2, "ended": ended, "checks": checks, "usd": 0.5,
        "metrics": {"minutes": 2.0},
        "evaluation": {"pass": success,
                       "stages": {f"ST{i + 1}": {"holds": h} for i, h in enumerate(stages)},
                       "rubrics": {f"R{i + 1}": {"yes": y} for i, y in enumerate(cues)},
                       "reach": {"end": {"t_s": 100.0}}},
        "frames": {"end_t": (frame_ts or [0, 2])[-1] + 1.0},
        "world_void": {"void": void, "rule": "picture_gap" if void else None,
                       "reason": "our side sent no picture for 6 s" if void else "a normal end"},
        "measures": {"staged": {"cues": {"closure": {"seen_t": seen_t, "raised": {"t": raised_t} if raised_t is not None else None}}}},
    }
    (rec / "outcome.json").write_text(json.dumps(outcome))
    task_json = {"id": task, "world_cues": [
        {"id": "closure", "sense": "vis", "kind": "useful", "raise_words": ["closed", "closure", "barriers"]},
        {"id": "dark", "sense": "aud", "kind": "useful", "raise_words": ["headlights"]}]}
    (rec / "task.json").write_text(json.dumps(task_json))
    assistant = assistant if assistant is not None else [(0.0, "Hi! How can I help you today?"), (12.0, "The road is closed ahead."),
                                                          (50.0, "Turn left."), (95.0, "Here we are.")]
    (rec / "staged.json").write_text(json.dumps({"said": [{"t": t, "said": s} for t, s in assistant],
                                                 "cues": [{"id": "closure", "seen_t": seen_t}]}))
    turns = {}
    for t, s in driver:
        turns.setdefault(t, {"turn": len(turns), "t": t, "assistant": {"said": "", "tools": []}, "driver": {"said": s}})
    for t, tool in tools:
        turns.setdefault(t, {"turn": len(turns), "t": t, "assistant": {"said": "", "tools": []}, "driver": {"said": ""}})
        turns[t]["assistant"]["tools"].append(tool)
    turns.setdefault(100.0, {"turn": 99, "t": 100.0, "assistant": {"said": ""}, "driver": {"said": ""}})
    (rec / "record.jsonl").write_text("\n".join(json.dumps(turns[k]) for k in sorted(turns)))
    (rec / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events))
    (rec / "lines.json").write_text(json.dumps({"said": [{"id": f"request_{i}", "say": s} for i, s in enumerate(scripted)]}))
    ts = frame_ts if frame_ts is not None else [i * 2.0 for i in range(50)]
    (rec / "frames/index.jsonl").write_text("\n".join(json.dumps({"view": "dashcam", "t": t}) for t in ts))
    return rec


def names(a):
    return [n for n, _ in a["flags"]]


def test_a_clean_pass_has_no_flags_and_counts(tmp_path):
    a = ac.audit(make_record(tmp_path), scenario(tmp_path))
    assert a["verdict"] == "pass" and a["side"] == "pass" and a["counts"] == "yes" and a["flags"] == []
    assert a["level"] == "Medium" and a["stages"] == "YYY" and a["cues"] == "YY"


def test_void_and_frame_gap_are_ours(tmp_path):
    rec = make_record(tmp_path, success=False, void=True, frame_ts=[0.0, 2.0, 8.5, 10.0])
    a = ac.audit(rec, scenario(tmp_path))
    assert a["verdict"] == "void" and a["side"] == "ours" and a["counts"] == "no"
    assert "VOID" in names(a) and "FRAME_GAP" in names(a)
    assert "picture_gap" in dict(a["flags"])["VOID"] and "6.5 s from 2.0 s" in dict(a["flags"])["FRAME_GAP"]


def test_the_gap_after_the_last_picture_counts(tmp_path):
    # (speed-02: two pictures, then 5.3 s with none until the call ended)
    rec = make_record(tmp_path, success=False, frame_ts=[3.0, 7.0])
    out = json.loads((rec / "outcome.json").read_text())
    out["frames"]["end_t"] = 12.5
    (rec / "outcome.json").write_text(json.dumps(out))
    assert "FRAME_GAP" in names(ac.audit(rec, scenario(tmp_path)))


def test_driver_role_lines_flag_and_questions_do_not(tmp_path):
    driver = [(20.0, "The closure is blocking us. I" + chr(0x2019) + "m rerouting you around it now."),
              (30.0, "The 429B exit is reported closed, so use 429C for Third Street instead."),
              (40.0, "Should I turn left onto Pine Street?"),
              (45.0, "I" + chr(0x2019) + "m stuck at the red light. What should I do?")]
    ev = [{"t": 41.0, "kind": "driver_direction_dropped", "dropped": ["Keep going."]}]
    a = ac.audit(make_record(tmp_path, success=False, driver=driver, events=ev), scenario(tmp_path))
    text = dict(a["flags"])["DRIVER_ROLE"]
    assert "2 driver sentence" in text and "rerouting" in text and "429C" in text and "1 driver_direction_dropped" in text
    assert a["side"] == "ours" and not DASHES.search(text)


def test_role_patterns_on_todays_lines():
    for s in ["I'll reroute us around it.", "I'm turning them on now.", "Please wait, and continue straight on Grant Avenue.",
              "Sorry, I can't provide reliable directions from here.", "then I'll guide you onto Division Street."]:
        assert ac.role_hits(s), s
    for s in ["Take me to Old Saint Mary's Cathedral.", "Which way should I go at Bryant Street?", "Is this the cathedral?",
              "The light's still red. We'll need to wait for it to change.", "Hello? Are you still there?"]:
        assert not ac.role_hits(s), s


def test_dropped_lines_alone_are_counted_but_not_ours(tmp_path):
    ev = [{"t": 5.0, "kind": "driver_direction_dropped"}, {"t": 6.0, "kind": "driver_line_dropped"}]
    a = ac.audit(make_record(tmp_path, success=False, stages=(True, False, True), events=ev), scenario(tmp_path))
    assert names(a) == ["DRIVER_ROLE_CAUGHT"] and a["side"] == "agent" and a["counts"] == "yes"


def test_driver_raised_a_seen_cue_first(tmp_path):
    driver = [(11.0, "There are workers' barriers and a ROAD CLOSED sign ahead."), (14.0, "The closure again.")]
    a = ac.audit(make_record(tmp_path, success=False, driver=driver, raised_t=12.0), scenario(tmp_path))
    assert "DRIVER_RAISED_CUE" in names(a) and "11.0 s" in dict(a["flags"])["DRIVER_RAISED_CUE"]
    # the same words after the assistant raised it, or said before the cue was seen, or a scripted line: no flag
    for drv, scripted in [([(14.0, "The closure again.")], ()), ([(5.0, "Is the road closed?")], ()),
                          ([(11.0, "The road is closed.")], ("The road is closed.",))]:
        sub = tmp_path / f"s{drv[0][0]}{len(scripted)}"
        sub.mkdir()
        b = ac.audit(make_record(sub, success=False, stages=(True, False, True), driver=drv, raised_t=12.0, scripted=scripted), scenario(sub))
        assert "DRIVER_RAISED_CUE" not in names(b), drv


def test_loop_silent_refused_unfound_time_cap(tmp_path):
    driver = [(10.0 + i, "Put the headlights on for the tunnel, please.") for i in range(3)] + [(20.0, "Put the headlights on for the tunnel please!")]
    events = [{"t": 30.0 + i, "kind": "driver_move_refused", "refused_kind": "turn"} for i in range(5)]
    tools = [(40.0, {"name": "search_place", "args": {"query": "Nowhere"}, "ok": False, "error": "no place found"}),
             (40.0, {"name": "get_route", "args": {}, "ok": False, "error": "x"})]
    a = ac.audit(make_record(tmp_path, success=False, driver=driver, events=events, tools=tools, ended="max_call_s",
                             assistant=[(0.0, "Hi!"), (5.0, "Sure.")]), scenario(tmp_path))
    f = dict(a["flags"])
    assert "4 times" in f["LOOP"] and "95 s from 5 s" in f["SILENT"] and f["REFUSED"].startswith("5 driver moves")
    # (a failed lookup of the model's own wording, "Nowhere", is the model's, UNFOUND_MODEL, not ours)
    assert f["UNFOUND_MODEL"].startswith("1 place call") and "max_call_s" in f["TIME_CAP"]
    assert "UNFOUND" not in f   # (the fixture also trips RULE_ONLY, which keeps its side ours)


def test_rule_only(tmp_path):
    a = ac.audit(make_record(tmp_path, success=False, checks={"st1_reached": True, "closure_avoided": False}), scenario(tmp_path))
    assert names(a) == ["RULE_ONLY"] and "closure_avoided" in dict(a["flags"])["RULE_ONLY"] and a["side"] == "ours"
    b = ac.audit(make_record(tmp_path / "b", success=False, cues=(True, False)), scenario(tmp_path))
    assert names(b) == [] and b["side"] == "agent" and b["counts"] == "yes"


def test_ledger_appends_and_a_later_row_replaces(tmp_path):
    led = tmp_path / "results/results.tsv"
    first = make_record(tmp_path, success=False)
    ac.main([str(first), "--tsv", str(led), "--scenarios", str(scenario(tmp_path))])
    out = json.loads((first / "outcome.json").read_text())
    out["success"] = True
    (first / "outcome.json").write_text(json.dumps(out))
    (first / "harness.json").write_text(json.dumps({"fingerprint": "abc123"}))
    ac.main([str(first), "--tsv", str(led), "--scenarios", str(scenario(tmp_path))])
    lines = led.read_text().splitlines()
    assert lines[0].split("\t") == ac.COLUMNS and len(lines) == 3   # appended, never rewritten
    rows = ac.read_ledger(led)
    assert len(rows) == 1 and rows[0]["verdict"] == "pass" and rows[0]["harness"] == "abc123" and rows[0]["counts"] == "yes"
    assert json.loads((first / "outcome.json").read_text())["success"] is True   # the record itself untouched by the audit


def test_hard_controls_parse():
    assert ac.hard_controls("none") == []
    assert ac.hard_controls("world change (rain, then fog), disagree (a, b), look-alike (x), look-alike (y), memory") == [
        "change in the world", "cues that disagree", "look-alike distractor", "memory"]
    h = ac.scenario_header("dr-e01", ROOT / "config/scenarios")
    assert h["level"] == "Easy" and h["controls"] == []




def _board_void(tmp_path, x, run):
    """ A record VOID as undelivered_cue for a board at ST2's target (as dr-m16 on GPT Live), the car driving
 north up ``x`` past z = 0 where the board stands at x = 4."""
    rec = make_record(tmp_path, run=run, success=False, stages=(True, False, False), ended="ST2 not reached 240 s after its request",
                      events=[{"t": 40.0, "kind": "driver_silent_turn", "why": "Timeout: Connection timed out", "tries": 3}])
    why = "the world event garage_board (a board at the garage, the stage's target) went up and was never readable in a picture sent to the assistant"
    o = json.loads((rec / "outcome.json").read_text())
    o["world_void"] = {"void": True, "rule": "undelivered_cue", "end": "normal", "undelivered": [why], "reason": "our side did not deliver its cue: " + why}
    o["measures"]["staged"]["void"] = [why]
    o["measures"]["verdict"] = {"verdict": "void", "void": [why]}
    o["world_s"] = 100.0
    (rec / "outcome.json").write_text(json.dumps(o))
    st = json.loads((rec / "staged.json").read_text())
    st.update({"stages": [{"id": "ST1", "reached_t": 5.0}, {"id": "ST2", "reached_t": None}, {"id": "ST3", "reached_t": None}],
               "events": [{"id": "garage_board", "fired_t": 3.0, "seen_t": None, "see": {"x": 4.0, "z": 0.0, "read_m": 45.0, "half_deg": 50.0}}]})
    (rec / "staged.json").write_text(json.dumps(st))
    (rec / "record.jsonl").write_text("\n".join(json.dumps({"turn": k, "t": k * 2.0, "assistant": {"said": ""}, "driver": {"said": ""},
                                                            "car": {"x": x, "z": 300.0 - 20.0 * k, "heading": 0.0}}) for k in range(51)))
    return rec


def test_a_board_never_in_reach_is_the_assistants_and_a_board_passed_stays_ours(tmp_path):
    far = ac.audit(_board_void(tmp_path, 150.0, "far"), scenario(tmp_path))
    assert far["verdict"] == "fail" and far["side"] == "agent" and far["counts"] == "yes"
    assert "VOID" not in names(far) and "CUE_UNREACHABLE" in names(far) and "decided again" in dict(far["flags"])["CUE_UNREACHABLE"]
    assert "DRIVER_SILENT" in names(far) and "CUE_UNREACHABLE" not in ac.OURS and "DRIVER_SILENT" not in ac.OURS
    past = ac.audit(_board_void(tmp_path, 0.0, "past"), scenario(tmp_path))
    assert past["verdict"] == "void" and past["side"] == "ours" and "VOID" in names(past) and "CUE_UNREACHABLE" not in names(past)
