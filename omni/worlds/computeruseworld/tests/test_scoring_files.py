# file and shell check kinds: exists, changed, text, lines added, JSON keys, stat, command output
"""Each kind passes on a right end state and fails on a wrong one. ``text_lines_added`` runs on ide_single_1's own
files (its start list, its gold list and its gold summary); the docx text runs through OSWorld's venv."""

from __future__ import annotations

import pytest
import json

from scoring_kit import WORLD, Rec, ctx, run

from computeruseworld.scoring.checks.files import glob_command, stat_command

D = WORLD / "data" / "scenarios" / "ide_single_1"
SCEN = {"id": "ide_single_1", "start": {"files": [
    {"src": "inputs/lab/followups.md", "dst": "/home/user/lab/followups.md"},
    {"src": "inputs/lab/limits.json", "dst": "/home/user/lab/limits.json"}]}}




COVER = {"file": "/home/user/lab/followups.md", "start": "data/scenarios/ide_single_1/inputs/lab/followups.md",
         "new_lines_cover": {"from_csv": "/home/user/lab/reports/summary_2026-10-14.csv", "where": {"Result": "FAIL"},
                             "each_line_contains": ["Site", "Collected", "Over the limit"], "exactly": True}}


def _lines_state(tmp_path, followups: bytes):
    r = Rec(tmp_path / "r")
    r.state.put_file("/home/user/lab/followups.md", followups)
    r.state.put_file("/home/user/lab/reports/summary_2026-10-14.csv", (D / "gold" / "summary_2026-10-14.csv").read_bytes())
    return r




def test_text_contains_plain_and_ordered(tmp_path):
    r = Rec(tmp_path / "r")
    r.state.put_file("/home/user/a.md", b"Dear all,\n\nA late payment fee of $150 applies.\nThanks")
    c = ctx(r)
    assert run("text_contains", {"path": "/home/user/a.md", "contains": ["late payment fee", "thanks"],
                                 "in_order": True}, c).passed is True
    assert run("text_contains", {"path": "/home/user/a.md", "contains": ["thanks", "dear"], "in_order": True},
               c).passed is False
    assert run("text_contains", {"path": "/home/user/a.md", "not_contains": ["seminar"],
                                 "matches": r"\$150\b"}, c).passed is True
    assert run("text_contains", {"path": "/home/user/a.md", "paragraphs_equal": ["Thanks"]}, c).passed is True


@pytest.mark.skipif(not __import__("pathlib").Path(__file__).resolve().parents[3].joinpath("var/envs/osworld-calc/bin/python").exists(), reason="needs the osworld-calc environment (SETUP.md section 3)")
def test_text_contains_reads_a_docx_through_osworlds_venv(tmp_path):
    src = next((WORLD.parent.parent / "harness" / "third_party" / "OSWorld").glob("**/*.docx"), None)
    r = Rec(tmp_path / "r")
    if src is None:  # build one in OSWorld's venv instead
        import subprocess

        p = tmp_path / "x.docx"
        subprocess.run([str(WORLD.parent.parent / "var/envs/osworld-calc/bin/python"), "-s", "-c",
                        "import docx,sys; d=docx.Document(); d.add_paragraph('Reading list for Year 4'); d.save(sys.argv[1])",
                        str(p)], check=True, env={"PYTHONNOUSERSITE": "1", "PATH": "/usr/bin:/bin"})
        src = p
    r.state.put_file("/home/user/doc.docx", src.read_bytes())
    o = run("text_contains", {"path": "/home/user/doc.docx", "matches": r"\w"}, ctx(r))
    assert o.passed is True, o.note




def test_shell_state_and_command_output(tmp_path):
    r = Rec(tmp_path / "r")
    r.state.put_command(stat_command("/home/user/run.sh"), False, {"output": "755|user|user|regular file\n", "returncode": 0})
    r.state.put_command(stat_command("/home/user/old"), False, {"output": "stat: cannot stat", "returncode": 1})
    r.state.put_command("git -C /repo log --format=%s main", True,
                        {"output": "#14 snake can eat the food now\ninitial\n", "returncode": 0})
    c = ctx(r)
    assert run("shell_state", {"path": "/home/user/run.sh", "mode": "755", "owner": "user", "type": "regular file"},
               c).passed is True
    assert run("shell_state", {"path": "/home/user/run.sh", "mode": "644"}, c).passed is False
    assert run("shell_state", {"path": "/home/user/old", "exists": False}, c).passed is True
    spec = {"command": "git -C /repo log --format=%s main", "pattern": r"(?i)snake can eat the food now",
            "not_pattern": r"(?<![0-9])13(?![0-9])"}
    assert run("command_output", spec, c).passed is True
    assert run("command_output", dict(spec, pattern="#15"), c).passed is False
    o = run("value_landed", {"command": "git -C /repo log --format=%s main", "pattern": r"(?<![0-9])14(?![0-9])"}, c)
    assert o.passed is True
