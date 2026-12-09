# the two grading settings of a stop (strict, the default; lenient: 10 m and partial credit for a stop reached before its waypoint)
from types import SimpleNamespace as NS

import pytest

from pedestrianworld.call import scoring as SC


class Streets:
    def side(self, frontage, x, z):
        return ("n",)


def _task(stages, places):
    return NS(stages=stages, place=lambda k: places[k], claim_for=lambda st, s: False)


def _stand(x, z, t0, t1):
    return [{"t": t0 + i * 0.5, "x": x, "z": z, "state": "stand"} for i in range(int((t1 - t0) / 0.5) + 1)]


DOOR = (0.0, 0.0)
PLACES = {"wp": NS(door=(100.0, 0.0), frontage="A"), "shop": NS(door=DOOR, frontage="B")}


def test_strict_is_the_default_and_keeps_5_m():
    assert SC.grading_mode() == "strict"
    task = _task([NS(id="ST1", type="reach", stop="shop", within_m=5.0, still_s=2.0)], PLACES)
    track = _stand(8.0, 0.0, 10.0, 20.0)   # stood 8 m from the door
    req = {"ST1": {"stage": "ST1", "t": 0.0}}
    assert SC.arrivals(task, track, [], req, 30.0, Streets()) == {}
    assert "ST1" in SC.arrivals(task, track, [], req, 30.0, Streets(), grading="lenient")


def test_lenient_credits_a_stop_reached_before_its_waypoint():
    task = _task([NS(id="ST1", type="via", stop="wp", within_m=18.0, still_s=0.0),
                  NS(id="ST2", type="reach", stop="shop", within_m=5.0, still_s=2.0)], PLACES)
    track = _stand(3.0, 0.0, 10.0, 20.0)   # never near the waypoint, stood at the shop's door
    req = {"ST1": {"stage": "ST1", "t": 0.0}}
    assert SC.arrivals(task, track, [], req, 30.0, Streets()) == {}
    out = SC.arrivals(task, track, [], req, 30.0, Streets(), grading="lenient")
    assert "ST1" not in out and out["ST2"]["trigger"] == "waypoint_partial"


def test_unknown_grading_is_refused():
    with pytest.raises(ValueError):
        SC.grading_mode("loose")
