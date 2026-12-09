# the run bundle writer on a fake VM listing
"""The bundle keeps every file the agent made or changed (its own names and folders, plus our traceable copy),
skips caches and hidden internals, keeps the app, site and mail state, writes MANIFEST.json, never raises, skips
oracle replays, and takes the record at scoring so the run can be re-scored from it."""

import json
from pathlib import Path

from computeruseworld.scoring import bundle as B

H = "/home/user"


class FakePort:
    def __init__(self, files: dict, base: dict, fail_sites=False):
        self.files, self.base, self.fail_sites = files, base, fail_sites
        self.ops = []

    def listing(self):
        return {p: (len(b), "1000.%d" % (len(b) % 7)) for p, b in self.files.items()}

    def baseline(self):
        return self.base

    def mail_roots(self):
        return [H + "/.mail"]

    def mail_listing(self, root):
        return [p for p in self.files if p.startswith(root + "/")]

    def fetch_many(self, paths, dest):
        out = []
        for p in paths:
            if p in self.files:
                d = Path(dest) / p.lstrip("/")
                d.parent.mkdir(parents=True, exist_ok=True)
                d.write_bytes(self.files[p])
                out.append(p)
        return out

    def has_site_door(self, site):
        if self.fail_sites:
            raise RuntimeError("site door down")
        return True

    def site_query(self, site, path):
        if path == "/info":
            return {"ok": True, "result": {"tables": {"orders": {}}}}
        return {"ok": True, "result": [path]}

    def app_op(self, op, args):
        self.ops.append(op)
        return {"status": "completed", "receipt": {"op": op}}


def _doc():
    return {"id": "calc_e1", "apps": ["calc", "thunderbird"], "start": {"sites": ["supplier"], "files": []},
            "stages": [{"id": "ST1"}, {"id": "ST2"}, {"id": "ST3"}]}


def _record(tmp_path, name="lunaA"):
    rec = tmp_path / "exp" / name / "record" / "artifacts" / "task_x" / "sim_12345678-aa" / "calc"
    (rec / "post" / "collected").mkdir(parents=True)
    (rec / "post" / "collected" / "manifest.json").write_text("{}")
    (rec / "deployment.json").write_text(json.dumps({"text_mode": {"agent": "luna"}}))
    (rec / "events.jsonl").write_text("")
    (rec / "actions.jsonl").write_text("")
    return rec


FILES = {
    H + "/Documents/Mock results.pdf": b"%PDF new",                 # new
    H + "/Documents/Year 11.xlsx": b"changed sheet",               # changed (size differs)
    H + "/Documents/untouched.txt": b"same",                       # unchanged
    H + "/Desktop/Mock results.pdf": b"%PDF second",                # same name, another folder
    H + "/.cache/thumb.png": b"cache",                             # cache: skipped
    H + "/.config/libreoffice/registry.xcu": b"internal",          # hidden internals: skipped
    H + "/.mail/Inbox": b"mbox",                                   # the mail root: under state/mail/root
}
BASE = {H + "/Documents/Year 11.xlsx": (4, "1000.4"), H + "/Documents/untouched.txt": (4, "1000.4"),
        H + "/Documents/gone.txt": (3, "999.0")}


def test_bundle_writes_files_state_and_manifest(tmp_path):
    rec = _record(tmp_path)
    port = FakePort(FILES, BASE)
    rep = B.bundle_after_call(_doc(), rec, port, root=tmp_path / "bundles")
    out = Path(rep["bundle"])
    assert out == tmp_path / "bundles" / "calc_e1" / "lunaA"
    man = json.loads((out / "MANIFEST.json").read_text())
    got = {e["vm_path"]: e for e in man["files"]}
    assert sorted(got) == [H + "/Desktop/Mock results.pdf", H + "/Documents/Mock results.pdf",
                           H + "/Documents/Year 11.xlsx"]
    assert got[H + "/Documents/Mock results.pdf"]["source"] == "home_new"
    assert got[H + "/Documents/Year 11.xlsx"]["source"] == "home_changed"
    e = got[H + "/Documents/Mock results.pdf"]
    assert (out / "files" / "Documents" / "Mock results.pdf").read_bytes() == b"%PDF new"
    assert e["agent_name"] == "Mock results.pdf" and e["bytes"] == 8 and len(e["sha256"]) == 64
    assert {"vm_path", "agent_name", "saved_at", "stage", "bytes", "sha256"} <= set(e)
    names = sorted(p.name for p in (out / "files_by_task").iterdir())
    # the first of two same-named files (path order) keeps the bare name; the second gets its folders
    assert names == ["calc_e1_lunaA__Documents__Mock results.pdf", "calc_e1_lunaA__Mock results.pdf",
                     "calc_e1_lunaA__Year 11.xlsx"]
    assert (out / "state" / "sites" / "supplier" / "tables" / "orders.json").is_file()
    assert (out / "state" / "apps" / "calc.json").is_file()
    assert (out / "state" / "mail" / "thunderbird_snapshot.json").is_file()
    assert (out / "state" / "mail" / "root" / "home" / "user" / ".mail" / "Inbox").read_bytes() == b"mbox"
    lst = json.loads((out / "state" / "home_listing.json").read_text())
    assert lst["deleted_since_setup"] == [H + "/Documents/gone.txt"] and lst["baseline"] == "vm"
    assert (out / "state" / "collected" / "manifest.json").is_file()
    assert json.loads((rec / "post" / "run_bundle.json").read_text())["bundle"] == str(out)
    assert man["errors"] == []


def test_bundle_never_raises_and_logs_errors(tmp_path):
    rec = _record(tmp_path)
    rep = B.bundle_after_call(_doc(), rec, FakePort(FILES, BASE, fail_sites=True), root=tmp_path / "b")
    man = json.loads((Path(rep["bundle"]) / "MANIFEST.json").read_text())
    assert man["count"] == 3 and any("site door down" in e for e in man["errors"])

    class Broken:
        def __getattr__(self, k):
            raise RuntimeError("VM gone")
    rep = B.bundle_after_call(_doc(), _record(tmp_path / "x"), Broken(), root=tmp_path / "b2")
    assert "bundle" in rep or "error" in rep


def test_oracle_replays_and_the_switch_get_no_bundle(tmp_path, monkeypatch):
    rec = _record(tmp_path)
    (rec / "deployment.json").write_text(json.dumps({"text_mode": {"agent": "oracle"}}))
    assert B.bundle_after_call(_doc(), rec, FakePort(FILES, BASE), root=tmp_path / "b") == {
        "skipped": "an oracle replay (text_mode.agent: oracle)"}
    (rec / "deployment.json").write_text("{}")
    monkeypatch.setenv("CUW_RUN_BUNDLE", "off")
    assert "skipped" in B.bundle_after_call(_doc(), rec, FakePort(FILES, BASE), root=tmp_path / "b")


def test_finish_copies_the_record_and_fills_stages(tmp_path):
    rec = _record(tmp_path)
    rep = B.bundle_after_call(_doc(), rec, FakePort(FILES, BASE), root=tmp_path / "b")
    (rec / "post" / "saved_files.json").write_text(json.dumps({"files": [
        {"path": H + "/Documents/Mock results.pdf", "stage": "ST3", "t": 41.0, "tool": "calc_save"}]}))
    (rec / "post" / "evaluation.json").write_text(json.dumps({"_summary": {"passed": True, "stages_held": 3}}))
    assert B.finish(rec)["record_copied"] is True
    out = Path(rep["bundle"])
    man = json.loads((out / "MANIFEST.json").read_text())
    e = {x["vm_path"]: x for x in man["files"]}[H + "/Documents/Mock results.pdf"]
    assert e["stage"] == "ST3" and e["tool"] == "calc_save" and man["scored"]["passed"] is True
    assert (out / "state" / "record" / "deployment.json").is_file()
    assert (out / "state" / "record" / "post" / "evaluation.json").is_file()
    # re-scoring the bundle's own copy does not copy it onto itself
    assert B.finish(out / "state" / "record") is None


def test_a_second_call_of_the_same_name_gets_its_own_folder(tmp_path):
    a = B.bundle_after_call(_doc(), _record(tmp_path / "one"), FakePort(FILES, BASE), root=tmp_path / "b")
    b = B.bundle_after_call(_doc(), _record(tmp_path / "two"), FakePort(FILES, BASE), root=tmp_path / "b")
    assert a["bundle"] != b["bundle"] and Path(b["bundle"]).name == "lunaA_12345678"


def test_run_id_and_baseline_parsing():
    assert B.run_id_of(Path("/x/scen/video/av9/record/artifacts/t/sim_1/calc")) == "av9"
    assert B.parse_listing("12\t1000.5\t/home/user/a b.txt\nbad\n") == {"/home/user/a b.txt": (12, "1000.5")}
    assert B.hidden("/home/user/.config/x") and not B.hidden("/home/user/Documents/x")
