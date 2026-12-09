# a spoken file name carries no letter case; collection takes the one same-folder file that differs only in case
from computeruseworld.scoring.state import case_twin


class FakeVM:
    def __init__(self, names):
        self.names = names

    def execute(self, command, shell=False):
        return {"returncode": 0, "output": "\n".join(self.names)}


def test_one_case_twin_stands_in():
    vm = FakeVM(["Supplier invoices October.xlsx", "Supplier Invoices October Checked.xlsx"])
    assert case_twin(vm, "/home/user/Documents/Supplier invoices October checked.xlsx") == \
        "/home/user/Documents/Supplier Invoices October Checked.xlsx"


def test_no_twin_or_two_twins_is_none():
    assert case_twin(FakeVM(["a.xlsx"]), "/d/b.xlsx") is None
    assert case_twin(FakeVM(["B.xlsx", "b.XLSX"]), "/d/b.xlsx") is None


# ------------------------------------------------------------------ folders along the path too
import json  # noqa: E402

from computeruseworld.scoring.state import (FinalState, REDERIVED, StateWriter, case_path, case_resolve,  # noqa: E402
                                            collect)

DOCS = "/home/user/Documents"


class TreeVM:
    """A VM with a few files: ``ls -1A``, ``test -e``, fetch, and a shell command that lists a folder it ``cd``s into
 (os_vscode_h1's check, ``cd <folder> && find. -type f``)."""

    def __init__(self, files: dict):
        self.files = dict(files)
        self.ran: list = []
        self.base_url = "test"

    def _names(self, folder):
        folder = folder.rstrip("/") or "/"
        kids = {p[len(folder):].lstrip("/").split("/")[0] for p in self.files if p.startswith(folder.rstrip("/") + "/")}
        return sorted(kids) if kids else None

    def execute(self, command, shell=False):
        self.ran.append(command)
        if isinstance(command, list) and command[:2] == ["ls", "-1A"]:
            n = self._names(command[2])
            return {"returncode": 0, "output": "\n".join(n)} if n else {"returncode": 2, "output": ""}
        if isinstance(command, list) and command[:2] == ["test", "-e"]:
            return {"returncode": 0 if command[2] in self.files or self._names(command[2]) else 1}
        if isinstance(command, str) and command.startswith("cd "):
            folder = command[3:].split(" &&")[0]
            n = self._names(folder)
            return {"returncode": 0 if n else 1, "output": " ".join("./" + x for x in n or [])}
        return {"returncode": 127, "output": ""}

    def fetch(self, path):
        return self.files.get(path)


EVID = {DOCS + "/audit-evidence-2026Q3/README.md": b"index", DOCS + "/audit-evidence-2026Q3/auth.yaml": b"k: v",
        DOCS + "/audit-evidence-2026Q3-final.zip": b"PK", DOCS + "/other.txt": b"x"}


def _listdir(vm):
    return lambda f: vm._names(f)


def test_a_folder_spelled_with_other_case_is_found():
    vm = TreeVM(EVID)
    assert case_path(DOCS + "/audit-evidence-2026q3/README.md", _listdir(vm)) == (
        DOCS + "/audit-evidence-2026q3", DOCS + "/audit-evidence-2026Q3")
    assert case_path("~/Documents/audit-evidence-2026q3-final.zip", _listdir(vm)) == (
        "~/Documents/audit-evidence-2026q3-final.zip", "~/Documents/audit-evidence-2026Q3-final.zip")
    assert case_path(DOCS + "/audit-evidence-2026Q3/README.md", _listdir(vm)) == (None, None)     # as written
    assert case_path(DOCS + "/nothing-like-it/README.md", _listdir(vm)) == (None, None)
    cmd, subs = case_resolve('z = glob.glob("%s/audit-evidence-2026q3*.zip"); cd %s/audit-evidence-2026q3/' % (DOCS, DOCS),
                             _listdir(vm))
    assert cmd == 'z = glob.glob("%s/audit-evidence-2026Q3*.zip"); cd %s/audit-evidence-2026Q3/' % (DOCS, DOCS)
    assert subs == [{"said": DOCS + "/audit-evidence-2026q3", "found": DOCS + "/audit-evidence-2026Q3"}]


def test_two_case_variants_or_the_exact_name_never_match():
    vm = TreeVM(dict(EVID, **{DOCS + "/AUDIT-evidence-2026q3/x": b""}))
    assert case_resolve("cd %s/audit-evidence-2026q3" % DOCS, _listdir(vm)) == ("cd %s/audit-evidence-2026q3" % DOCS, [])
    vm = TreeVM(dict(EVID, **{DOCS + "/audit-evidence-2026q3/x": b""}))     # the exact spelling is there: kept
    assert case_resolve("cd %s/audit-evidence-2026q3" % DOCS, _listdir(vm))[1] == []


def test_collect_runs_the_check_with_the_case_matched_path_and_says_so(tmp_path):
    """os_vscode_h1: the agent made audit-evidence-2026Q3; the check cds into audit-evidence-2026q3. The command runs
 with the agent's spelling, the result file is fetched from it, and the evidence says the path matched ignoring
 letter case. Contents are not touched."""
    from scoring_kit import Rec, ctx, run

    cmd = "cd %s/audit-evidence-2026q3 && find . -type f | sort" % DOCS
    scen = {"id": "t", "stages": [{"id": "ST1", "check": {"by": "ours", "kind": "command_output", "command": cmd,
                                                          "pattern": "^./README.md ./auth.yaml$"}}],
            "evaluation": {"result_files": [DOCS + "/audit-evidence-2026q3/README.md"]}}
    r = Rec(tmp_path / "r")
    r.user(1.0, "Collect the evidence into audit-evidence-2026q3 in my Documents.")
    r.write()
    vm = TreeVM(EVID)
    root = collect(scen, r.dir, vm, osworld=False)
    m = json.loads((root / "manifest.json").read_text())
    e = next(v for v in m["commands"].values() if v["command"] == cmd)
    assert e["output"] == "./README.md ./auth.yaml" and e["ran"] == cmd.replace("2026q3", "2026Q3")
    assert e["path_case"] == [{"said": DOCS + "/audit-evidence-2026q3", "found": DOCS + "/audit-evidence-2026Q3"}]
    f = m["files"][DOCS + "/audit-evidence-2026q3/README.md"]
    assert f["stored"] and f["matched_case"] == DOCS + "/audit-evidence-2026Q3/README.md" and f["path_case"]
    c = ctx(r, scen)
    o = run("command_output", scen["stages"][0]["check"], c)
    assert o.passed is True and "path matched ignoring letter case" in o.note and "2026Q3" in o.note, o.note
    assert any(x.get("what") == "path_case" for x in c.ev.read)


def test_rederived_results_lie_over_the_collected_ones(tmp_path):
    """post/collected/rederived.json (re-derived offline after the VM was gone) is read like a collected result."""
    from computeruseworld.scoring.state import command_key

    w = StateWriter(tmp_path / "collected", vm="test")
    w.put_command("cd /x && ls", True, {"output": "", "returncode": 1})
    w.save()
    (tmp_path / "collected" / REDERIVED).write_text(json.dumps({"commands": {command_key("cd /x && ls", True): {
        "command": "cd /x && ls", "shell": True, "output": "a", "returncode": 0, "error": None,
        "path_case": [{"said": "/x", "found": "/X"}], "rederived": "offline test"}}}))
    st = FinalState(tmp_path / "collected")
    assert st.command("cd /x && ls", True)["output"] == "a"
    assert json.loads((tmp_path / "collected" / "manifest.json").read_text())["commands"]   # the manifest is left as is


def test_a_quoted_path_keeps_its_spaces():
    """thunderbird_m1: "Estuary sediment" said as "estuary sediment", inside quotes, with a space in the name."""
    vm = TreeVM({DOCS + "/Manuscripts/Estuary sediment/r.pdf": b"%PDF", DOCS + "/Manuscripts/Other/x.pdf": b""})
    cmd = 'find %s -ipath "%s/manuscripts/estuary sediment/*"; cat "%s/manuscripts/estuary sediment/r.pdf"' % (
        DOCS, DOCS, DOCS)
    got, subs = case_resolve(cmd, _listdir(vm))
    assert got == cmd.replace("manuscripts/estuary sediment", "Manuscripts/Estuary sediment")
    assert {"said": DOCS + "/manuscripts/estuary sediment", "found": DOCS + "/Manuscripts/Estuary sediment"} in subs
    got, subs = case_resolve(["ls", DOCS + "/manuscripts/estuary sediment"], _listdir(vm))
    assert got == ["ls", DOCS + "/Manuscripts/Estuary sediment"]
