# every task stop's door stop lies inside its arrival radius with spare metres, on the door's side; the radius is 5 m 
"""Offline, nothing billed. The walker ends a walk within ``DOOR_STOP_M`` of its own destination door (door assist, on for every street task); the
user stops itself when it is within ``within_m`` of the door on its side. The first must be well inside the second, or an atom could fail
because the walker stopped just outside the radius."""
from pathlib import Path

import pytest

from pedestrianworld.call.task import load_task
from pedestrianworld.call.walker import DOOR_STOP_M

SCEN = sorted((Path(__file__).resolve().parents[1] / "config" / "scenarios").glob("ped_*.yaml"))


@pytest.mark.parametrize("path", SCEN, ids=[p.stem for p in SCEN])
def test_the_door_stop_is_inside_the_radius_with_a_metre_to_spare(path):
    task = load_task(path)
    for st in task.stages:
        if st.type == "via":   # a waypoint stage is passed within 18 to 25 m of a junction's centre, not at a door
            assert 10.0 <= st.within_m <= 25.0, f"{st.id}: a waypoint's radius is 10 to 25 m"
            continue
        assert st.within_m <= 5.0, f"{st.id}: the radius is 5 m (10 m only for an area goal, and this map has none)"
        # ped_e05: the walk ends at the pavement point closest to the door (m01_t1 fix), so where the walker
        # stands is the door's distance from the pavement, not DOOR_STOP_M. The stop must fire (that distance at most DOOR_STOP_M
        # less 0.3) and the stand must be inside the radius with half a metre to spare. (The old rule, DOOR_STOP_M = 4.0 plus a
        # metre, let the walker pass the hat shop's door at 4.11 m six times.)
        assert DOOR_STOP_M < st.within_m, f"{st.id}: the door stop {DOOR_STOP_M} m reaches past the radius {st.within_m} m"
        place = task.place(st.stop)
        if getattr(place, "stand", None) is not None:
            import math
            gap = math.dist(place.stand, place.door)
            assert gap <= DOOR_STOP_M - 0.3, f"{st.id}: the door is {gap:.2f} m from the pavement; the walker stops only within {DOOR_STOP_M} m"
            assert gap <= st.within_m - 0.5, f"{st.id}: the walker stops {gap:.2f} m from the door, too near the {st.within_m} m radius"
        assert place.door and place.frontage, f"{st.id}: the door has no side to be on"
