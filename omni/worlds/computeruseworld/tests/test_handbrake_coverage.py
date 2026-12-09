# replay every solvable oracle of data/apps/coverage_handbrake.json through the handbrake op code
"""coverage_handbrake.json as a measurement: each solvable oracle runs through the real op bodies with the HandBrake
window and the job runner faked; the HandBrakeCLI command lines (or the queue) must hold what `expect` says."""
import json
import os

import pytest

from computeruseworld.vm.app_ops import handbrake as hb

WORLD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(WORLD, "data", "apps", "coverage_handbrake.json")) as f:
    COVERAGE = json.load(f)
SOLVABLE = [t for t in COVERAGE["tasks"] if t["status"] == "solvable"]
OUTSIDE = COVERAGE["outside"]["tasks"]
# loop 2: the Studio ideas plus the tasks drawn from HandBrake's own 1.5 documentation
ALL_SOLVABLE = SOLVABLE + [t for t in OUTSIDE if t["status"] == "solvable"]


class Gui(object):
    def show(self, source, preset=None, dest=None):
        return True

    def mirror(self, dest, start=None, end=None):
        return {"mirrored": True}

    def main_windows(self):
        return []


class Ctx(object):
    def __init__(self):
        self.started = []

    def start_job(self, kind, argv, cwd=None, env=None, outputs=None):
        self.started.append({"argv": argv, "outputs": outputs})
        return "handbrake-job-%010d" % len(self.started)


def test_coverage_file_is_consistent():
    tools = json.load(open(os.path.join(WORLD, "tools", "apps", "handbrake", "agent", "tools.json")))["tools"]
    names = set(t["name"] for t in tools)
    assert COVERAGE["summary"]["solvable"] == len(SOLVABLE) == 7      # loop 3: the crop idea
    for summ, tasks in ((COVERAGE["summary"], COVERAGE["tasks"]), (COVERAGE["outside"]["summary"],
                                                                   COVERAGE["outside"]["tasks"])):
        solv = [t for t in tasks if t["status"] == "solvable"]
        assert all(isinstance(t["as_asked"], bool) for t in solv)
        assert summ["yes_as_asked"] == sum(1 for t in solv if t["as_asked"])
    for t in COVERAGE["tasks"]:
        if t["status"] == "solvable":
            assert all(c["tool"] in names for c in t["oracle"])
        else:
            assert t["missing"] and "oracle" not in t
    o = COVERAGE["outside"]
    assert o["summary"]["tasks"] == len(OUTSIDE) >= 15
    assert o["summary"]["solvable"] == sum(1 for t in OUTSIDE if t["status"] == "solvable")
    for t in OUTSIDE:
        assert t["source_url"].startswith("https://handbrake.fr/docs/en/1.5.0/") and t["task"]
        if t["status"] == "solvable":
            assert all(c["tool"] in names for c in t["oracle"])
        else:
            assert t["missing"] and "oracle" not in t
    for t in ALL_SOLVABLE:
        assert t["writes"] and all(x.startswith("/home/user/") for x in t["reads"] + t["writes"]), t["id"]
    text = json.dumps(COVERAGE)
    dd = "-" * 2      # a double hyphen is allowed only as a CLI flag (HandBrakeCLI options in the notes)
    assert "\u2014" not in text and "\u2013" not in text and dd not in text.replace('"' + dd, "").replace(
        " " + dd, "")


@pytest.mark.parametrize("task", ALL_SOLVABLE, ids=[t["id"] for t in ALL_SOLVABLE])
def test_oracle_replays(task, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Videos").mkdir(parents=True)
    (home / "Videos" / "master.mp4").write_bytes(b"x")
    (home / "Videos" / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")
    monkeypatch.setattr(hb, "HOME", str(home))
    monkeypatch.setattr(hb, "STATE_PATH", str(home / ".cuw" / "hb.json"))
    monkeypatch.setattr(hb, "GUI", Gui())
    monkeypatch.setattr(hb, "_PRESET_CACHE", {"names": hb.PRESETS_151})
    ctx = Ctx()
    ops = {"handbrake_open_source": lambda a: hb.do_open_source(a), "handbrake_encode": lambda a: hb.do_encode(a, ctx),
           "handbrake_add_to_queue": lambda a: hb.do_add_to_queue(a), "handbrake_start_queue":
           lambda a: hb.do_start_queue(a, ctx),
           # stopping needs a running job: checked live (test_shotcut_live) and in S6's VM run, not here
           "handbrake_stop_encode": lambda a: None}
    for c in task["oracle"]:
        args = {k: (v.replace("/home/user", str(home)) if isinstance(v, str) else v) for k, v in c["args"].items()}
        ops[c["tool"]](args)
    exp = task["expect"]
    if "argv_has" in exp:
        argv = ctx.started[-1]["argv"]
        for x in exp["argv_has"]:
            assert x in argv, (x, argv)
        assert [os.path.basename(o) for o in ctx.started[-1]["outputs"]] == exp["outputs"]
    if "queue_outputs" in exp:
        assert len(ctx.started) == 1 and ctx.started[0]["argv"][:2] == ["/bin/sh", "-c"]
        assert [os.path.basename(o) for o in ctx.started[0]["outputs"]] == exp["queue_outputs"]
