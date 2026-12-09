# trial pacing 09, the staged freeway alerts' unit tests
"""The stages before a freeway exit or fork (``src/cardrive/episode.py`` ``HighwayStages``), tested with hand-made
navigation states and no page: each stage given once, a stage already passed skipped, a re-plan inside a stage, two
manoeuvres close together, and the scoring's measures (``scoring._highway_alerts``). The page's lane guidance is
tested in ``web/tests/seam2/guide.test.mjs``.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import scoring as S  # noqa: E402
from californiaworld.cardrive.episode import HighwayStages, stage_label  # noqa: E402

CALL = yaml.safe_load((ROOT / "config/world.yaml").read_text())["call"]
W = 100.0  # (the turn window at about 56 mph: 4 s of travel)


def _st(in_m, *, text="take the exit toward Bayshore Boulevard", link=7, kind="exit", lane=2, cross=2, off=False):
    guide = {"split": "exit" if kind == "exit" else "fork", "side": "right", "use": [0], "to_cross": cross, "say": f"in {in_m / 1609.344:.1f} mi, {text}"}
    return {"car": {"speedMph": 55, "lane": lane, "lanes": 4},
            "navigation": {"offRoute": off, "next": {"type": kind, "text": text, "link": link, "inM": in_m, "guide": guide}}}


def _drive(stages, metres, **kw):
    """The stages given as the car comes up from the first distance to the last, one check each."""
    return [(m, a["stage"]) for t, m in enumerate(metres) if (a := stages.check(float(t), _st(m, **kw), W)) is not None]


def test_the_world_default_is_2_mi_1_mi_500_m_and_the_close_approach():
    assert CALL["highway_alerts_m"] == [3219, 1609, 500] and CALL["highway_alert_near"] is True
    assert [stage_label(m) for m in (3219, 1609, 500, 250)] == ["2 mi", "1 mi", "500 m", "250 m"]


def test_each_stage_once_in_order_from_far_out():
    s = HighwayStages([3219, 1609, 500], True)
    got = _drive(s, [5000, 4000, 3300, 3200, 3100, 2000, 1600, 1500, 900, 499, 400, 300, 199, 150, 99, 50, 20])
    assert got == [(5000, "ahead"), (3200, "2 mi"), (1600, "1 mi"), (499, "500 m"), (199, "close"), (99, "now")]
    assert all(e["given"] for e in s.log) and len(s.log) == 6
    a = HighwayStages([3219, 1609, 500], True)
    a.check(0.0, _st(5000), W)
    alert = a.check(1.0, _st(1600, lane=2, cross=2), W)
    assert alert["text"].startswith("Highway alert (1 mi): in 1.0 mi, take the exit") and "lane 3 of 4" in alert["text"]
    assert alert["to_cross"] == 2 and alert["lane"] == 2
    now = a.check(2.0, _st(90), W)
    assert now["stage"] == "now" and now["text"].startswith("Exit now:")


def test_a_stage_already_passed_when_the_route_starts_is_skipped():
    s = HighwayStages([3219, 1609, 500], True)
    got = _drive(s, [1200, 1100, 600, 480, 300])
    assert got == [(1200, "ahead"), (480, "500 m")], "the 2 mi and 1 mi stages were behind the car when the route began"
    skipped = [e for e in s.log if not e["given"]]
    assert [e["stage"] for e in skipped] == ["2 mi", "1 mi"] and all("already passed" in e["why"] for e in skipped)


def test_a_replan_inside_a_stage_neither_repeats_nor_wakes_twice():
    s = HighwayStages([3219, 1609, 500], True)
    assert _drive(s, [2000, 1500], link=7) == [(2000, "ahead"), (1500, "1 mi")]
    # off the route (a miss elsewhere), then a new route that leads to the same exit: its stages are not given again
    assert s.check(2.0, _st(1400, off=True), W) is None
    assert s.check(3.0, _st(1300), W) is None, "the 1 mi stage was given before the re-plan"
    # a re-plan onto another exit, 1.2 km out: a new manoeuvre, its passed stages skipped, announced once
    a = s.check(4.0, _st(1200, text="take the exit toward Silver Avenue", link=9), W)
    assert a["stage"] == "ahead"
    assert s.check(5.0, _st(1150, text="take the exit toward Silver Avenue", link=9), W) is None


def test_two_close_manoeuvres_the_nearer_ones_stages_win():
    s = HighwayStages([3219, 1609, 500], True)
    fork = dict(text="keep left onto James Lick Freeway", link=3, kind="keep_left", cross=1)
    exit_ = dict(text="take the exit toward Bayshore Boulevard", link=7)
    # the fork is next from 2.5 km; while it is, the exit 600 m past it has no stage of its own
    got = _drive(s, [2500, 1600, 480, 190, 90], **fork)
    assert [g for _, g in got] == ["ahead", "1 mi", "500 m", "close", "now"]
    # past the fork, the exit is next 640 m on: one announcement, then its 500 m stage, never its 2 mi or 1 mi
    got = [(m, a["stage"]) for t, m in enumerate([640, 520, 495, 300]) if (a := s.check(10.0 + t, _st(m, **exit_), W)) is not None]
    assert got == [(640, "ahead"), (495, "500 m")]
    assert {e["stage"] for e in s.log if not e["given"] and e["link"] == 7} == {"2 mi", "1 mi"}


def test_stages_crossed_in_one_turn_give_only_the_nearest():
    s = HighwayStages([3219, 1609, 500], True)
    assert _drive(s, [3500, 1500]) == [(3500, "ahead"), (1500, "1 mi")]
    assert [e["why"] for e in s.log if not e["given"]] == ["crossed in the same turn as a nearer stage"]


def test_off_with_an_empty_list_and_no_near_stages_and_never_for_a_city_turn():
    assert HighwayStages([], False).check(0.0, _st(1000), W) is None
    s = HighwayStages([3219, 1609, 500], True)
    st = _st(1000)
    st["navigation"]["next"]["guide"] = None  # (a city turn: the page gives no lane guidance)
    assert s.check(0.0, st, W) is None
    st["navigation"]["next"].update(type="right")
    assert s.check(1.0, st, W) is None


def test_the_measures_say_whether_the_assistant_spoke_after_each_stage():
    lines = [{"turn": k, "t": float(k), "assistant": {"said": said, "tools": []}} for k, said in enumerate(["", "In 1 mile, take the exit.", "", "", ""])]
    aj = {"highway_alerts_m": [3219, 1609, 500], "near": True, "stages": [
        {"t": 0.0, "stage": "2 mi", "given": False, "why": "already passed when it became the next manoeuvre", "lane": 2},
        {"t": 0.0, "stage": "ahead", "given": True, "lane": 2, "to_cross": 2},
        {"t": 1.0, "stage": "1 mi", "given": True, "lane": 2, "to_cross": 2},
        {"t": 3.0, "stage": "500 m", "given": True, "lane": 0, "to_cross": 0}]}
    m = S._highway_alerts(lines, aj)
    assert m["given"] == 3 and m["passed_over"] == 1 and m["spoke_after"] == 1
    ahead, one, five = [x for x in m["stages"] if x["given"]]
    assert ahead["spoke"] is False, "its words came after the next stage, so they are that stage's"
    assert one["spoke"] and one["spoke_in_turn"] and one["spoke_after_s"] == 0.0
    assert five["spoke"] is False and five["lane"] == 0
