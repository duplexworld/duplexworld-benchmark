# a cue's own moment, when and with (src/call/cue_moment.py, copied from the original Midtown world; moment_of read from this world's walker), 
"""Offline, nothing billed. Ported from the original Midtown world ``tests/test_cue_moment.py``: the pure rules are the same; the walker
is Pedestrian world's (``near_kerb``, ``last_crossing``); NYC's world-cue and errand-cue code is not here."""
from types import SimpleNamespace

import pytest

from pedestrianworld.call import cue_moment as CM


def _w(walking=False, kerb=False, last_crossing=None):
    return SimpleNamespace(walking=walking, near_kerb=lambda: kerb, last_crossing=last_crossing)


def test_the_moment_is_read_from_the_walker():
    assert CM.moment_of(_w(), 10.0) == {"corner": False, "crossing": False}                 # standing mid block
    assert CM.moment_of(_w(kerb=True), 10.0)["corner"]                                      # at a kerb, or the far kerb
    assert not CM.moment_of(_w(walking=True, kerb=True), 10.0)["corner"]                    # walking: no corner moment
    on = _w(walking=True, last_crossing={"t": 5.0, "cross_s": 8.0})
    assert CM.moment_of(on, 9.0)["crossing"] and not CM.moment_of(on, 14.0)["crossing"]     # within its crossing time
    assert not CM.moment_of(_w(last_crossing={"t": 5.0}), 9.0)["crossing"]                  # standing: not on it
    assert CM.moment_of(_w(walking=True, last_crossing={"t": 5.0}), 16.0)["crossing"]       # no time given: CROSS_S (12 s)


def test_a_cue_with_no_moment_of_its_own_is_never_held():
    st = {}
    assert CM.holds({"id": "a"}, 5.0, 5.0, {"corner": False, "crossing": False}, [], st) and st == {}
    assert not CM.timed({"id": "a", "delay_s": 4}) and CM.timed({"id": "a", "when": "corner"})


@pytest.mark.parametrize("cue,moment,come,want", [
    ({"id": "a", "when": "corner"}, {"corner": False, "crossing": False}, [], False),
    ({"id": "a", "when": "corner"}, {"corner": True, "crossing": False}, [], True),
    ({"id": "a", "when": "crossing"}, {"corner": True, "crossing": False}, [], False),
    ({"id": "a", "when": "crossing"}, {"corner": False, "crossing": True}, [], True),
    ({"id": "a", "with": "b"}, {"corner": False, "crossing": False}, [], False),
    ({"id": "a", "with": "b"}, {"corner": False, "crossing": False}, ["b"], True),
    ({"id": "a", "when": "crossing", "with": "b"}, {"corner": False, "crossing": True}, [], False),
    ({"id": "a", "when": "crossing", "with": "b"}, {"corner": False, "crossing": True}, ["b"], True),
    ({"id": "a", "when": "corner"}, None, [], True),
])
def test_a_cue_waits_for_its_moment(cue, moment, come, want):
    assert CM.holds(cue, 10.0, 8.0, moment, come, {}) is want


def test_a_moment_that_never_comes_does_not_lose_the_cue_and_the_miss_is_kept():
    st = {}
    cue, never = {"id": "shout", "when": "crossing"}, {"corner": False, "crossing": False}
    assert not CM.holds(cue, 20.0, 8.0, never, [], st) and st == {}
    assert CM.holds(cue, 38.0, 8.0, never, [], st)
    assert st["missed"]["shout"] == {"t": 38.0, "waited_for": ["when crossing"]}


def test_the_task_check_names_a_wrong_when_or_with():
    ids = ["a", "b"]
    assert CM.shape_probs({"id": "a", "when": "corner", "with": "b"}, ids) == []
    assert "when kerb" in CM.shape_probs({"id": "a", "when": "kerb"}, ids)[0]
    assert "no such cue" in CM.shape_probs({"id": "a", "with": "c"}, ids)[0]
    assert "with itself" in CM.shape_probs({"id": "a", "with": "a"}, ids)[0]


def test_the_walker_notes_the_city_crossing_event():
    from pedestrianworld.call.walker import Walker

    w = Walker.__new__(Walker)
    w.__dict__.update(way=[], walking=True, waiting=False, held=None, stop_reason=None, where={}, moves=[], stopped_t=None, metres=0.0,
                      _last_xz=None, _face_after=None, door_xz=None, free_dropped=0, trail=[], last_crossing=None)
    w.update({"events": [{"kind": "crossing", "i": 3, "slot": 1}]}, 42.0)
    assert w.last_crossing == {"t": 42.0}
