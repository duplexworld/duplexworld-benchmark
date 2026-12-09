# tests of the coding check kinds (hidden_tests, http_probe, metric_rerun, unit_state, git_state)
"""The probes' outputs here are real: tests/fixtures/code_checks/make_outputs.py ran each probe in the docker stand-in
for the image's project venv on a good and a bad fixture project (proj_good, proj_bad: a spots-left badge in a card's
header or footer, a full class that answers a message or crashes, a predictor that flags a 0.62 confidence or not, a
repository whose commit fixes the badge or also changes settings.py and leaves a stray file). The verdicts below were
checked by hand against those outputs. The systemctl output of unit_state is written by hand in the
format ``systemctl --user show`` prints."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from computeruseworld.scoring.calllog import CallLog
from computeruseworld.scoring.checks import code
from computeruseworld.scoring.context import Ctx, Fail
from computeruseworld.scoring.evidence import Evidence
from computeruseworld.scoring.registry import KINDS, lint_part, load_all
from computeruseworld.scoring.state import FinalState, StartState, StateWriter

FX = Path(__file__).resolve().parent / "fixtures" / "code_checks"
WORLD = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _fixture_world(monkeypatch):
    monkeypatch.setattr(code, "WORLD", FX / "world")
    load_all()


def _specs() -> dict:
    return json.loads((FX / "specs.json").read_text())


def _ctx(tmp_path: Path, variant: str) -> tuple[Ctx, dict]:
    out = json.loads((FX / ("outputs_%s.json" % variant)).read_text())
    w = StateWriter(tmp_path / "collected")
    for c in out["commands"].values():
        w.put_command(c["command"], True, {"output": c["output"], "returncode": c["returncode"]})
    w.save()
    scen = {"id": "fx", "start": {"files": []}}
    ev = Evidence()
    return Ctx(scen, WORLD, StartState(scen, WORLD), FinalState(tmp_path / "collected"), CallLog([], []), ev=ev), out


def _run(kind: str, spec: dict, ctx: Ctx):
    spec = {k: v for k, v in spec.items() if k != "kind"}
    return KINDS[kind].fn(dict(spec, by="ours", kind=kind), ctx)






@pytest.mark.parametrize("variant,want", [("good", True), ("bad", False)])
def test_http_probe(tmp_path, variant, want):
    ctx, _ = _ctx(tmp_path, variant)
    o = _run("http_probe", _specs()["http"], ctx)
    assert o.passed is want, o.note
    if not want:   # the badge is in the footer, not the header; booking the full class is a 500
        assert "answered 500" in o.note and "card-header" in o.note


def test_selector_and_tree():
    root = code.parse_html('<div class="a b" id="x"><p data-k="1">one <b>two</b></p><img src=y><p>three</p></div>')
    assert [n.all_text() for n in code.select(root, "div.a p")] == ["one two", "three"]
    assert len(code.select(root, "#x [data-k=1] b")) == 1
    assert code.select(root, "p[data-k]")[0].attrs["data-k"] == "1"
    assert code.select(root, "span") == []
    with pytest.raises(Exception):
        code.select(root, "div > p")


@pytest.mark.parametrize("variant,want", [("good", True), ("bad", False)])
def test_metric_rerun(tmp_path, variant, want):
    ctx, _ = _ctx(tmp_path, variant)
    o = _run("metric_rerun", _specs()["rerun"], ctx)
    assert o.passed is want, o.note
    if not want:   # a.png predicted 5 (label 3): 0.75; b.png at 0.62 not flagged with a 0.5 threshold
        assert "accuracy 0.750" in o.note and "b.png has needs_review 'false'" in o.note


@pytest.mark.parametrize("variant,want", [("good", True), ("bad", False)])
def test_git_state(tmp_path, variant, want):
    ctx, out = _ctx(tmp_path, variant)
    o = _run("git_state", dict(_specs()["git"], base=out["base"]), ctx)
    assert o.passed is want, o.note
    if not want:   # 'wip' does not say fix badge; settings.py changed; tmp.txt left untracked
        assert "a commit whose message and files match" in o.note
        assert "uncommitted changes" in o.note and "settings.py" in o.note


SHOW = """@@unit nightly-export.service
Id=nightly-export.service
LoadState=loaded
ActiveState=inactive
SubState=dead
Result=success
ExecMainStatus=0
InvocationID=7f1c
EnvironmentFiles=/home/user/bakery/etc/export.env (ignore_errors=no)
IsEnabled=static
IsActive=inactive
@@unit nightly-export.timer
Id=nightly-export.timer
TimersCalendar={ OnCalendar=*-*-* 02:00:00 ; next_elapse=Wed 2026-10-21 02:00:00 BST }
IsEnabled=enabled
IsActive=active
@@unit bakery-shop.service
Id=bakery-shop.service
InvocationID=a9b8
IsEnabled=enabled
IsActive=active
StartInvocationID=a9b8
"""


def _unit_ctx(tmp_path: Path, spec: dict) -> Ctx:
    w = StateWriter(tmp_path / "collected")
    w.put_command(code._unit_cmd(spec), True, {"output": SHOW, "returncode": 0})
    w.save()
    scen = {"id": "fx", "start": {"files": []}}
    return Ctx(scen, WORLD, StartState(scen, WORLD), FinalState(tmp_path / "collected"), CallLog([], []), ev=Evidence())


def test_unit_state(tmp_path):
    spec = {"units": [
        {"unit": "nightly-export.service", "properties": {"Result": "success", "EnvironmentFiles": {"matches": "/etc/export\\.env"}}},
        {"unit": "nightly-export.timer", "active": True, "enabled": True, "calendar_before": "02:30"},
        {"unit": "bakery-shop.service", "active": True, "restarted": False, "start_invocation_file": "/tmp/x"}]}
    o = _run("unit_state", spec, _unit_ctx(tmp_path, spec))
    assert o.passed is True, o.note
    spec["units"][1]["calendar_before"] = "01:30"
    spec["units"][2]["restarted"] = True
    o = _run("unit_state", spec, _unit_ctx(tmp_path / "2", spec))
    assert o.passed is False and "daily time" in o.note and "invocation" in o.note


def test_calendar_times():
    assert code.calendar_times("{ OnCalendar=*-*-* 02:00:00 ; next_elapse=x }") == [120]
    assert code.calendar_times("{ OnCalendar=Mon..Fri *-*-* 03:15:00 ; x } { OnCalendar=*-*-* 22:05 ; y }") == [195, 1325]


def test_lint_accepts_the_specs_and_refuses_typos():
    for spec in _specs().values():
        kind = spec["kind"]
        part = dict({k: v for k, v in spec.items() if k != "kind"}, by="ours", kind=kind)
        assert lint_part(part, "stage") == [], (kind, lint_part(part, "stage"))
    assert lint_part({"by": "ours", "kind": "http_probe", "project": "/p", "start": "x",
                      "requests": [{"id": "a", "path": "/", "elements": [{"select": "div>p"}]}]}, "stage")
    assert lint_part({"by": "ours", "kind": "hidden_tests", "project": "/p", "tests": ["t.py"], "must_pas": []},
                     "stage")


def test_needs_embed_the_hidden_files_only_at_collection():
    """The hidden test reaches the VM inside the collection command (base64), never as a start file."""
    import base64

    need = KINDS["hidden_tests"].needs(dict(_specs()["hidden"]), {"id": "fx"})
    assert len(need) == 1 and need[0].shell
    body = (FX / "world" / "data" / "scenarios" / "fx" / "hidden" / "test_cuw_hidden.py").read_bytes()
    assert base64.b64encode(body).decode() in need[0].command


def test_no_probe_output_is_not_a_pass(tmp_path):
    ctx, _ = _ctx(tmp_path, "good")
    spec = dict(_specs()["hidden"], tests=["hidden/test_cuw_hidden.py"], own_tests="other")
    with pytest.raises(Exception):   # a command never collected: NotCollected, the part is undecided
        _run("hidden_tests", spec, ctx)
