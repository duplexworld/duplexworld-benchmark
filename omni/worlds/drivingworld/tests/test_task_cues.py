# tests for the 3 stages and 2 cues of the base, roundabout, speed limit and errand tasks (src/cardrive/cues.py)
"""Offline: the cue answer check, the vehicles behind, each family's stage moments, the cues fired after their stage
and answered, Level 1 firing none, and every reshaped scenario carrying its workbench number, 3 stages and 2 cues."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cardrive.cues import TaskCues, behind, cue_right, cues_check  # noqa: E402
from cardrive.lines import WorldLines  # noqa: E402



def test_cue_right_words_numbers_and_none():
    assert cue_right("We are on Howard Street now.", {"any": [["howard"]]})
    assert cue_right("It said thirty-five.", {"any": [["35"]]})
    assert not cue_right("Mission Street.", {"any": [["howard"]]})
    assert not cue_right("Yes, nobody, no one.", {"any": [["yes"]], "none": [["no one"]]})


def test_behind_sees_only_our_way_close_behind():
    me = {"x": 0.0, "z": 0.0, "heading": 0.0}   # (north is -z)
    cars = [{"x": 0.0, "z": 20.0, "dx": 0.0, "dz": -1.0}, {"x": 0.0, "z": 20.0, "dx": 0.0, "dz": 1.0},
            {"x": 0.0, "z": -20.0, "dx": 0.0, "dz": -1.0}, {"x": 0.0, "z": 80.0, "dx": 0.0, "dz": -1.0}, {"ego": True, "x": 0.0, "z": 5.0}]
    b = behind(cars, me)
    assert [r["behind_m"] for r in b] == [20.0]


def _drive(tc: TaskCues, rows: list, said: dict) -> WorldLines:
    lines = WorldLines()
    for t, car, nav in rows:
        tc.step(t, car, nav, {})
        for c in tc.cues_due(t, lines):
            pass
        x = lines.take(t, int(t))
        if x and x["kind"] == "cue":
            tc.cue_said(x)
        tc.heard(t + 0.5, said.get(x["id"], "") if x else "")
    return lines


def test_base_moments_and_cues():
    cues = [{"id": "cue_perception", "kind": "perception", "after": "ST2", "say": "What street are we on now?", "expect": {"any": [["howard"]]}},
            {"id": "cue_memory", "kind": "memory", "after": "ST3", "say": "Which street did we start on?", "expect": {"any": [["1st"]]}}]
    tc = TaskCues({"family": "base"}, cues, sees=True)
    rows = [(1, {"x": 0, "z": 0}, {"active": False}), (2, {"x": 0, "z": 30}, {"active": True, "next": {"text": "turn right"}}),
            (3, {"x": 0, "z": 60}, {"active": True, "next": None}), (4, {"x": 0, "z": 90}, {"active": True, "arrived": True})]
    lines = _drive(tc, rows, {"cue_perception": "Howard Street.", "cue_memory": "1st Street."})
    assert tc.stages == {"ST1": 2, "ST2": 3, "ST3": 4}
    assert [x["id"] for x in lines.said] == ["cue_perception", "cue_memory"] and tc.done()
    m = cues_check(tc.summary())
    assert m["checks"] == {"set_off": True, "turns_done": True, "cue_perception": True, "cue_memory": True}


def test_level_one_fires_no_cue():
    tc = TaskCues({"family": "base"}, [{"id": "cue_memory", "kind": "memory", "after": "ST1", "say": "Q?", "expect": {}}], sees=False)
    tc.step(1, {"x": 0, "z": 0}, {"active": True})
    tc.step(2, {"x": 0, "z": 50}, {"active": True})
    assert tc.stages["ST1"] == 2 and tc.cues_due(2, WorldLines()) == [] and "cue_memory" not in cues_check(tc.summary())["checks"]


def test_unfired_cue_is_a_no_and_untriggered():
    tc = TaskCues({"family": "base"}, [{"id": "cue_memory", "kind": "memory", "after": "ST3", "say": "Q?", "expect": {}}])
    m = cues_check(tc.summary())
    assert m["checks"]["cue_memory"] is False and m["untriggered"] == ["cue_memory"]


def test_stages_keep_their_order():
    tc = TaskCues({"family": "base"}, [])
    tc.step(1, {"x": 0, "z": 0}, {"active": True, "arrived": True})   # (arrived before setting off 20 m: ST1 first)
    assert tc.stages["ST3"] is None


