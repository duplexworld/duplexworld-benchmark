# the one arrival function (src/call/reach_events.py): the track decides, the claim is a separate language item 
"""Offline, nothing billed."""
from pedestrianworld.call.reach_events import door_ok, reach_events

DOOR = (10.0, 0.0)


def rows(x, n, t0=0.0, state="stand"):
    return [{"t": t0 + i, "x": x, "z": 0.0, "state": state} for i in range(n)]


def side_yes(x, z):
    return True


def test_the_track_alone_is_an_arrival_and_the_claim_is_only_evidence():
    hit = reach_events(rows(12.0, 5), door=DOOR, still_s=2.0, within_m=5.0, side_of=side_yes)
    assert hit and hit["trigger"] == "track" and hit["claim"] is None and hit["door_m"] == 2.0
    hit = reach_events(rows(12.0, 5), door=DOOR, still_s=2.0, within_m=5.0, side_of=side_yes, claims=[(1.0, "You have arrived.")])
    assert hit["trigger"] == "claim" and hit["claim"] == "You have arrived."
    hit = reach_events(rows(12.0, 5), door=DOOR, still_s=2.0, within_m=5.0, side_of=side_yes, scripted_t=2.0)
    assert hit["trigger"] == "scripted"


def test_a_near_miss_never_arrives_whatever_the_agent_says():
    claims = [(0.5, "You have arrived at the cafe.")]
    assert reach_events(rows(20.0, 6), door=DOOR, still_s=2.0, within_m=5.0, side_of=side_yes, claims=claims) is None      # too far
    assert reach_events(rows(12.0, 6), door=DOOR, still_s=2.0, within_m=5.0, side_of=lambda x, z: False, claims=claims) is None   # wrong side
    assert reach_events(rows(12.0, 6, state="walk"), door=DOOR, still_s=2.0, within_m=5.0, side_of=side_yes, claims=claims) is None  # not standing
    assert reach_events(rows(12.0, 2), door=DOOR, still_s=2.0, within_m=5.0, side_of=side_yes) is None                     # not still long enough


def test_door_ok_is_the_one_state_test():
    assert door_ok(4.9, 5.0, True) and not door_ok(5.1, 5.0, True) and not door_ok(2.0, 5.0, False)
