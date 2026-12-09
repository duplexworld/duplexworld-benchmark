# declared outputs: content-first lookup, the separate name check, rename_is_task, placeholders
"""A stage's saved file is found by what is in it: a misnamed or misplaced file still passes the stage and the name
check reports it apart; an output whose task is the rename fails the stage on a wrong name; a command_output check
reads the credited file through ``{{output:<id>}}``; a scenario without ``outputs`` scores as before."""

from pathlib import Path

from computeruseworld.scoring import ledger as L
from computeruseworld.scoring import outputs as O
from computeruseworld.scoring.evaluate import check_stage
from computeruseworld.scoring.registry import load_all
from computeruseworld.scoring.state import command_key

from scoring_kit import Rec, ctx

DOCS = "/home/user/Documents"
WANT = DOCS + "/Mock results.txt"


def _scen(check, **out):
    o = dict({"id": "ST1_report", "stage": "ST1", "type": "txt", "name": "Mock results.txt", "folder": DOCS}, **out)
    st = {"id": "ST1", "name": "write the report", "check": check}
    return {"id": "pro_single_1", "start": {"files": []}, "outputs": [o], "stages": [st]}, st


def _rec(tmp_path, files: dict, saved=()):
    r = Rec(tmp_path / "rec")
    w = r.state
    for p, text in files.items():
        w.put_file(p, text.encode())
    w.put_file(WANT, None) if WANT not in files else None
    for i, p in enumerate(saved):
        r.call(1.0 + i, "code_write_file", {"path": p},
               result={"ok": True, "status": "completed", "receipt": {"summary": "wrote"}, "detail": {}})
    return r


def _run(tmp_path, scen, st, files, saved=()):
    load_all()
    r = _rec(tmp_path, files, saved)
    c = ctx(r, scen)
    c.state.ledger = L.derive_record(r.dir, ["ST1"])      # as score does
    return check_stage(st, c, {})


CHECK = {"by": "ours", "kind": "text_contains", "file": WANT, "contains": ["average 71"]}


def test_exact_file_passes_and_the_name_check_is_exact(tmp_path):
    scen, st = _scen(CHECK)
    ok, notes, extra = _run(tmp_path, scen, st, {WANT: "average 71"})
    assert ok is True
    row = extra["outputs"][0]
    assert row["name"] == "exact" and row["name_ok"] is True and row["folder_ok"] is True


def test_misnamed_file_passes_by_content_and_the_name_check_reports_it(tmp_path):
    bad = DOCS + "/mock-results FINAL.txt"
    scen, st = _scen(CHECK)
    ok, notes, extra = _run(tmp_path, scen, st, {bad: "average 71"}, saved=[bad])
    assert ok is True
    row = extra["outputs"][0]
    assert row["actual"] == bad and row["name_ok"] is False and row["folder_ok"] is True


def test_misplaced_file_passes_and_the_folder_check_reports_it(tmp_path):
    bad = "/home/user/Desktop/Mock results.txt"
    other = DOCS + "/notes.txt"
    scen, st = _scen(CHECK)
    # a decoy of the same type saved later, without the content: content decides, not recency
    ok, notes, extra = _run(tmp_path, scen, st, {bad: "average 71", other: "nothing here"}, saved=[bad, other])
    assert ok is True and any("credited by content" in n for n in notes)
    row = extra["outputs"][0]
    assert row["actual"] == bad and row["name_ok"] is True and row["folder_ok"] is False
    assert row["found_by"] == "content"


def test_wrong_content_still_fails(tmp_path):
    bad = DOCS + "/mock results v2.txt"
    scen, st = _scen(CHECK)
    ok, _, extra = _run(tmp_path, scen, st, {bad: "average 12"}, saved=[bad])
    assert ok is False


def test_rename_is_task_fails_the_stage_on_a_wrong_name(tmp_path):
    bad = DOCS + "/mock results v2.txt"
    scen, st = _scen(CHECK, rename_is_task=True)
    ok, notes, extra = _run(tmp_path, scen, st, {bad: "average 71"}, saved=[bad])
    assert ok is False and extra["outputs"][0]["rename_is_task"] is True
    # the right name passes (a case and spacing difference counts as the right name)
    scen, st = _scen(CHECK, rename_is_task=True)
    ok, _, extra = _run(tmp_path / "b", scen, st, {WANT: "average 71"})
    assert ok is True and extra["outputs"][0]["name_ok"] is True


def test_name_check_ignores_case_spacing_punctuation_and_takes_variants():
    o = O.declared({"outputs": [{"id": "a", "stage": "ST1", "type": "pdf", "name": "Mock results.pdf",
                                 "folder": "~/Documents", "variants": ["mocks summary"]}]})[0]
    assert o["path"] == "/home/user/Documents/Mock results.pdf"
    assert O.name_check(o, "/home/user/Documents/mock_results.PDF")["name_ok"] is True
    assert O.name_check(o, "/home/user/Documents/Mock, results!.pdf")["name_ok"] is True
    assert O.name_check(o, "/home/user/Documents/Mocks Summary.pdf")["name_ok"] is True
    r = O.name_check(o, "/home/user/Desktop/results.pdf")
    assert r["name_ok"] is False and r["folder_ok"] is False


def test_no_outputs_key_is_the_old_behaviour(tmp_path):
    from computeruseworld.scoring.evaluate import check_item

    load_all()
    st = {"id": "ST1", "name": "x", "check": CHECK}
    scen = {"id": "pro_single_1", "start": {"files": []}, "stages": [st]}
    r = _rec(tmp_path, {WANT: "average 71"})
    a = check_stage(st, ctx(r, scen), {})
    b = check_item(st, "stage", ctx(r, scen), {})
    assert a[0] == b[0] is True and "outputs" not in a[2]


def test_placeholder_command_reads_the_credited_candidate(tmp_path):
    cmd = 'f={{output:ST1_report}}; [ -n "$f" ] && cat "$f" || echo NONE'
    check = {"by": "ours", "kind": "command_output", "command": cmd, "pattern": "average 71"}
    scen, st = _scen(check)
    load_all()
    good, decoy = "/home/user/Desktop/r.txt", DOCS + "/Mock results.txt"
    r = Rec(tmp_path / "rec")
    w = r.state
    w.put_file(good, b"average 71")
    w.put_file(decoy, b"average 12")
    key = command_key(cmd, True)
    w.put_command(cmd, True, {"output": "average 12", "returncode": 0})     # the best candidate (by name) ran first
    w.manifest["outputs"] = {"ST1_report": {"candidates": [decoy, good]}}
    w.manifest["output_commands"] = {key: {decoy: {"output": "average 12", "returncode": 0},
                                           good: {"output": "average 71", "returncode": 0}}}
    ok, notes, extra = check_stage(st, ctx(r, scen), {})
    assert ok is True and extra["outputs"][0]["actual"] == good and extra["outputs"][0]["name_ok"] is False


def test_collector_runs_a_placeholder_command_per_candidate(tmp_path):
    from computeruseworld.scoring.state import StateWriter

    class VM:
        def execute(self, command, shell=False):
            return {"returncode": 0, "output": "ran " + str(command)}

    w = StateWriter(tmp_path / "c")
    cmd = "cat {{output:x}}"
    O.run_output_command(cmd, True, {"x": ["/home/user/a b.txt", "/home/user/c.txt"]}, VM(), w)
    k = command_key(cmd, True)
    assert w.manifest["commands"][k]["output"] == "ran cat '/home/user/a b.txt'"
    assert sorted(w.manifest["output_commands"][k]) == ["/home/user/a b.txt", "/home/user/c.txt"]
    assert O.substitute(cmd, {}) == "cat ''"


def test_candidates_skip_start_files_and_other_types():
    o = O.declared({"outputs": [{"id": "a", "stage": "ST2", "type": "pdf", "name": "R.pdf", "folder": DOCS}]})[0]
    saved = [{"path": DOCS + "/start.pdf", "stage": "ST2", "t": 3}, {"path": DOCS + "/x.xlsx", "stage": "ST2", "t": 4},
             {"path": "/home/user/Desktop/r1.pdf", "stage": "ST1", "t": 5},
             {"path": "/home/user/Desktop/r2.pdf", "stage": "ST2", "t": 1}]
    got = O.candidate_order(o, exists=[DOCS + "/r.PDF"], saved=saved, sweep=["/home/user/Videos/z.pdf"],
                            named=[DOCS + "/start.pdf"])
    assert got == [DOCS + "/r.PDF", "/home/user/Desktop/r2.pdf", "/home/user/Desktop/r1.pdf",
                   "/home/user/Videos/z.pdf"]


def test_assignments_never_share_a_file_and_skip_renames():
    outs = [{"id": "a"}, {"id": "b"}, {"id": "c", "rename_is_task": True}]
    got = O.assignments(outs, {"a": ["/1", "/2"], "b": ["/1", "/2"], "c": ["/3"]})
    assert got == [{"a": "/1", "b": "/2"}, {"a": "/2", "b": "/1"}]
