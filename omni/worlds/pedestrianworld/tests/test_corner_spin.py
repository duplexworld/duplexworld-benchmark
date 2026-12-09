# ported from the original Midtown world tests/test_corner_spin.py (the corner spin): tiny kinks in a walk way are folded, so a turn is made once and the short way
"""P08's route turns right from E 46th Street onto Lexington Avenue; the way the sidecar was given there began with a
0.45 m join due north, between the eastward and the southward pieces, and the walker spun about 270 degrees the wrong
way. ``src/nav/walking.py`` ``fold_kinks`` drops such plain points; the page then faces him straight down the avenue."""
import math

from pedestrianworld.nav.routes import bearing, turn_between
from pedestrianworld.nav.walking import KINK_M, StraightOn, fold_kinks

# the two ways of the record experiments/scenarios/base-2-helmsley-to-lexington-45th/call_video/display_in_world_l2
# (ops.jsonl walk_path), the first points of each
AFTER_TURN = [{"x": -10.38, "z": -49.6}, {"x": -10.34, "z": -50.05}, {"x": -11.7, "z": -47.51}, {"x": -16.06, "z": -39.42},
              {"x": -20.53, "z": -31.4}]
AT_CORNER = [{"x": -13.18, "z": -50.53}, {"x": -10.43, "z": -49.14, "turn": 261}, {"x": -10.38, "z": -49.6},
             {"x": -9.65, "z": -49.53}, {"x": -9.6524, "z": -49.5277, "slot": 61}, {"x": -1.4176, "z": -44.9423, "turn": 4767}]


def headings(way):
    return [bearing((a["x"], a["z"]), (b["x"], b["z"])) for a, b in zip(way, way[1:]) if math.dist((a["x"], a["z"]), (b["x"], b["z"])) > 1e-6]


def turned(start_heading, way):
    """The walker's heading turned through, piece by piece, each turn the short way (as the page eases it)."""
    h, total = start_heading, 0.0
    for b in headings(way):
        d = turn_between(h, b)
        total += d
        h = b
    return total


def test_the_kink_after_the_turn_is_folded():
    out = fold_kinks(AFTER_TURN)
    assert len(out) == len(AFTER_TURN) - 1
    assert all(math.dist((a["x"], a["z"]), (b["x"], b["z"])) >= KINK_M for a, b in zip(out[:2], out[1:3]))
    # walking east (about 95 degrees) and turning right onto Lexington Avenue (about 209): a right turn of about 113
    # degrees, never the 270 degree spin through north
    before, after = turned(95.0, AFTER_TURN), turned(95.0, out)
    assert before < -200            # (the spin, as the record had it: left through north)
    assert 90 < after < 130         # (one right turn)


def test_turning_points_and_kerbs_are_kept():
    out = fold_kinks(AT_CORNER)
    assert [q.get("turn") for q in out if "turn" in q] == [261, 4767]
    assert any("slot" in q for q in out)
    assert out[0] == AT_CORNER[0] and out[-1] == AT_CORNER[-1]
    assert all(abs(turn_between(a, b)) < 60 for a, b in zip(headings(out), headings(out)[1:]))


def test_a_way_with_no_kink_is_left_alone():
    way = [{"x": 0.0, "z": 0.0}, {"x": 5.0, "z": 0.0}, {"x": 10.0, "z": 0.0, "turn": 3}, {"x": 10.0, "z": 5.0}]
    assert fold_kinks(way) == way


def test_heading_slack_keeps_the_near_segment():
    # the heading chooses only among segments within
    # HEADING_SLACK_M of the nearest one, so a walker at a new route's start facing away is not matched 24 m ahead
    from pedestrianworld.nav import routes

    assert routes.HEADING_SLACK_M == 8.0
