# the saved-files ledger and content-first file resolution
"""A correct file saved under a slightly wrong name used to score 0 (calc_t3 live: "Supplier Invoices October
Checked.xlsx" for "...checked.xlsx"; shotcut celia_cram.mp4 for celia_clip.mp4; audacity balcony.mp3 for
balcony_dialogue.mp3). These tests pin the new rules: the ledger derived from a record's actions, the resolver's
order (exact, normalised, ledger in the stage, ledger from any stage), a naming stage that stays exact, the stage's
``name`` field, and the rescore of av41_calc_t3."""

import json
import shutil
from pathlib import Path

import pytest

from computeruseworld.scoring import ledger as L
from computeruseworld.scoring.context import Fail
from computeruseworld.scoring.state import NotCollected, collect_ledger, name_twin, StateWriter

from scoring_kit import Rec, ctx, run, xlsx

FIX = Path(__file__).resolve().parent / "fixtures" / "saved_files"
EXP = Path(__file__).resolve().parents[1] / "experiments" / "scenarios" / "calc_t3" / "video" / "av41_calc_t3"
DOCS = "/home/user/Documents"
WANT = DOCS + "/Supplier invoices October checked.xlsx"
GOT = DOCS + "/Supplier Invoices October Checked.xlsx"


# ------------------------------------------------------------------ names
def test_normalised_names_ignore_case_spacing_separators_and_extension_synonyms():
    assert L.norm_name("Supplier Invoices October Checked.xlsx") == L.norm_name("supplier_invoices-october checked.XLSX")
    assert L.norm_name("a.jpeg") == L.norm_name("A.jpg") and L.norm_name("x.tiff") == L.norm_name("x.tif")
    assert L.norm_name("p.htm") == L.norm_name("p.html") and L.norm_name("m.mpeg") == L.norm_name("m.mpg")
    assert L.norm_name("balcony.mp3") != L.norm_name("balcony_dialogue.mp3")
    assert L.norm_name("celia_cram.mp4") != L.norm_name("celia_clip.mp4")
    assert L.norm_name("a.png") != L.norm_name("a.jpg")


def test_name_relation_needs_the_same_folder():
    assert L.name_relation("/d/a b.xlsx", "/d/a b.xlsx") == "exact"
    assert L.name_relation("/d/a b.xlsx", "/d/A_B.XLSX") == "close"
    assert L.name_relation("/d/a b.xlsx", "/e/a b.xlsx") == "wrong"


def test_collection_takes_the_normalised_twin():
    class VM:
        def execute(self, command, shell=False):
            return {"returncode": 0, "output": "Supplier_Invoices-October Checked.xlsx\nother.xlsx"}
    assert name_twin(VM(), WANT) == DOCS + "/Supplier_Invoices-October Checked.xlsx"


# ------------------------------------------------------------------ the ledger from real records
def _ledger(name, stages=("ST1", "ST2", "ST3")):
    return L.derive_record(FIX / name, list(stages))








def test_writing_tools_each_give_a_path_and_failures_give_none():
    r = Rec(Path("/tmp/x_ledger_unused"))
    ok = lambda detail, summary="": {"ok": True, "status": "completed", "receipt": {"summary": summary}, "detail": detail}
    r.call(1, "writer_save", {"document": "a.docx", "save_as": "b.pdf"}, result=ok({"path": DOCS + "/b.pdf", "format": "pdf", "how": "exported"}))
    r.call(2, "chrome_download", {"what": "link"}, result=ok({"path": "/home/user/Downloads/x.pdf"}))
    r.call(3, "thunderbird_save_attachments", {}, result=ok({"bridge": {"paths": ["/tmp/a.csv", "/tmp/b.csv"]}}))
    r.call(4, "os_move", {"sources": ["~/Downloads/a.pdf"], "destination": "~/Documents/Inv"}, result=ok({"count": 1}))
    r.call(5, "os_archive", {"action": "compress", "archive": "~/Desktop/o.zip", "paths": ["~/x"]}, result=ok({"count": 1}))
    r.call(6, "vscode_rename_file", {"path": "/home/user/n/notes.txt", "new_name": "2026 meeting.md"}, result=ok({}))
    r.call(7, "os_copy", {"sources": ["~/SD/*.JPG"], "destination": "~/Pictures"}, result=ok({"count": 8}))
    r.call(8, "gimp_export_image", {"path": "/home/user/p.png"}, result={"ok": False, "status": "failed", "error": {"x": 1}})
    r.call(9, "os_run_command", {"command": "cp a b"}, result=ok({}))
    r.call(10, "calc_write_range", {}, result=ok({}))
    led = L.derive(r.actions, [], ["S1"])
    paths = [f["path"] for f in led["files"]]
    assert paths == [DOCS + "/b.pdf", "/home/user/Downloads/x.pdf", "/tmp/a.csv", "/tmp/b.csv",
                     "/home/user/Documents/Inv/a.pdf", "/home/user/Desktop/o.zip", "/home/user/n/2026 meeting.md", None]
    assert led["files"][4]["certain"] is False and led["files"][-1]["pattern"] == "~/SD/*.JPG"
    assert [u["command"] for u in led["unattributed"]] == ["cp a b"]


def test_stage_in_progress_follows_the_counted_requests():
    ev = [{"kind": "user_plan_request_counted", "t_mono": 5, "payload": {"n": 1, "t": 5}},
          {"kind": "user_plan_request_counted", "t_mono": 50, "payload": {"n": 2, "t": 50}}]
    assert L.stage_of(10, ["A", "B"], [(5, 1), (50, 2)], []) == "A"
    assert L.stage_of(60, ["A", "B"], [(5, 1), (50, 2)], []) == "B"
    assert L.stage_of(1, ["A", "B"], [], [(20, "A"), (40, "B")]) == "A"
    assert L.derive([], ev, ["A", "B"])["files"] == []


# ------------------------------------------------------------------ the resolver
def _scen(name_is_task=False, files=(WANT,)):
    st = {"id": "ST1", "check": {"by": "ours", "kind": "file_exists", "file": WANT}}
    if name_is_task:
        st["name_is_task"] = True
    return {"id": "t", "start": {"files": []}, "stages": [st], "evaluation": {"result_files": list(files)}}


def _ctx(tmp_path, stored, ledger=None, entry_extra=None, name_is_task=False):
    """``stored`` {vm path: workbook bytes marker}: each is written as a small workbook and put in the manifest."""
    rec = Rec(tmp_path / "rec")
    for i, p in enumerate(stored):
        f = xlsx(tmp_path / ("w%d.xlsx" % i), [["Supplier", "Invoice no", "Amount", "Status"], ["Hollow Farm Dairy", "HF-2291", 186.4, "Unpaid"]])
        rec.state.put_file(p, f.read_bytes())
    rec.state.manifest["files"].setdefault(WANT, {"missing": True})     # collected, and the VM had none
    for p, extra in (entry_extra or {}).items():
        rec.state.manifest["files"][p].update(extra)
    c = ctx(rec, _scen(name_is_task))
    c.state.ledger = {"files": ledger or []}
    c.item = c.scenario["stages"][0]
    rec.write()
    c.state = type(c.state)(rec.dir / "post" / "collected")
    c.state.ledger = {"files": ledger or []}
    return c


def L1(path, stage="ST1", t=10.0, tool="calc_save"):
    return {"path": path, "tool": tool, "stage": stage, "t": t, "format": L.ext_family(path), "certain": True}


def test_exact_path_wins_over_everything(tmp_path):
    c = _ctx(tmp_path, [WANT, GOT], [L1(GOT)])
    assert c.must(WANT) is not None
    assert c.names[0]["rule"] == "exact" and c.names[0]["name"] == "exact"


def test_normalised_name_in_the_same_folder_is_found(tmp_path):
    c = _ctx(tmp_path, [GOT])
    assert c.must(WANT) is not None
    assert c.names[0]["rule"] == "normalised" and c.names[0]["name"] == "close" and c.names[0]["actual"] == GOT


def test_a_collected_case_twin_counts_as_normalised(tmp_path):
    c = _ctx(tmp_path, [WANT], entry_extra={WANT: {"matched_name": GOT, "matched_case": GOT}})
    assert c.must(WANT) is not None
    assert c.names[0]["rule"] == "normalised"


def test_ledger_file_with_another_name_is_used_in_this_stage_then_any_stage(tmp_path):
    other = DOCS + "/Checked list.xlsx"
    c = _ctx(tmp_path, [other, DOCS + "/zz.xlsx"], [L1(other, "ST1", 9.0), L1(DOCS + "/zz.xlsx", "ST2", 20.0)])
    assert c.must(WANT) is not None
    assert c.names[0]["rule"] == "ledger: %s" % other and c.names[0]["name"] == "wrong"
    # no file of this stage: the last from any stage
    c = _ctx(tmp_path / "b", [other, DOCS + "/zz.xlsx"], [L1(other, "ST2", 9.0), L1(DOCS + "/zz.xlsx", "ST3", 20.0)])
    c.must(WANT)
    assert c.names[0]["actual"] == DOCS + "/zz.xlsx"          # the last one wins


def test_ledger_ignores_other_formats_start_files_and_other_named_paths(tmp_path):
    start = DOCS + "/Supplier invoices October.xlsx"
    c = _ctx(tmp_path, [start, DOCS + "/x.pdf"], [L1(start), L1(DOCS + "/x.pdf", tool="writer_save")])
    c.scenario["start"]["files"] = [{"src": "a", "dst": start}]
    with pytest.raises(Fail):
        c.must(WANT)
    assert c.names[0]["name"] == "none"


def test_ledger_file_that_was_never_collected_cannot_be_decided(tmp_path):
    c = _ctx(tmp_path, [], [L1(GOT)])
    c.state.manifest["files"][WANT] = {"missing": True}
    with pytest.raises(NotCollected):
        c.must(WANT)


def test_absence_checks_never_resolve(tmp_path):
    c = _ctx(tmp_path, [GOT], [L1(GOT)])
    c.state.manifest["files"][WANT] = {"missing": True}
    assert c.final(WANT) is None
    out = run("file_exists", {"file": WANT, "absent": True}, c)
    assert out.passed is True


def test_a_naming_stage_keeps_the_exact_name(tmp_path):
    c = _ctx(tmp_path, [GOT], [L1(GOT)], name_is_task=True)
    c.state.manifest["files"][WANT] = {"missing": True}
    with pytest.raises(Fail) as e:
        c.must(WANT)
    assert "the name is the task" in str(e.value) and GOT in str(e.value)
    assert c.names[0]["name"] == "wrong"
    # a collected twin stored under the expected key does not count either
    c = _ctx(tmp_path / "t", [WANT], entry_extra={WANT: {"matched_name": GOT}}, name_is_task=True)
    assert c.final(WANT) is None
    # the exact name still passes
    c = _ctx(tmp_path / "e", [WANT], name_is_task=True)
    assert c.must(WANT) is not None and c.names[0]["name"] == "exact"


def test_part_level_name_is_task_is_a_valid_key(tmp_path):
    c = _ctx(tmp_path, [GOT], [L1(GOT)])
    c.state.manifest["files"][WANT] = {"missing": True}
    out = run("file_exists", {"file": WANT, "name_is_task": True}, c)
    assert out.passed is False
    c.names = []
    out = run("file_exists", {"file": WANT}, c)
    assert out.passed is True and "the name is close" in out.note


def test_stage_name_field_in_the_evaluation(tmp_path):
    from computeruseworld.scoring.evaluate import name_of

    assert name_of([]) == "n/a"
    assert name_of([{"name": "exact"}, {"name": "close"}]) == "close"
    assert name_of([{"name": "close"}, {"name": "wrong"}, {"name": "none"}]) == "none"


# ------------------------------------------------------------------ the collection fix
class FakeVM:
    """A VM with a few files: execute answers stat, fetch the bytes."""
    base_url = "fake"

    def __init__(self, files):
        self.files = files

    def execute(self, command, shell=False):
        if command[0] == "stat":
            b = self.files.get(command[-1])
            return {"returncode": 1, "output": ""} if b is None else {"returncode": 0, "output": "regular file|%d" % len(b)}
        return {"returncode": 0, "output": ""}

    def fetch(self, path):
        return self.files.get(path)






# ------------------------------------------------------------------ rescoring av41_calc_t3
def _calc_record():
    dirs = sorted(EXP.glob("record/artifacts/*/sim_*/calc"))
    return dirs[0] if dirs else None





