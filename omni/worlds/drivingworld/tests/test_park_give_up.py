# a park the car cannot finish gives up and stops in its lane (paid skill_live_k4_a)
"""Paid call skill_live_k4_a: the driver pressed park at 14 mph, 38 m before the 3rd Street Shell; the car crept on at
about 1 mph for over 200 s and never parked (the kerb lane's stop never held, and the 8 s standing rule never starts while
the car moves). web/src/car/drive.js now stops a park that has not found its stop PARK_GIVE_UP_S after the press, and a
drive press cancels a park not yet made. Read from the source; the live page carries it from its next build."""
from pathlib import Path

DRIVE = Path(__file__).resolve().parents[1] / "web" / "src" / "car" / "drive.js"


def test_a_stuck_park_gives_up_and_stops():
    src = DRIVE.read_text()
    assert "const PARK_GIVE_UP_S = 12;" in src
    assert "c.parkAskT = sim.time;" in src
    assert ("if (c.parkWhenStopped && !c.parked && c.stopAt == null && !car.turn && c.parkAskT != null && "
            "sim.time - c.parkAskT >= PARK_GIVE_UP_S) c.stopAt = stopAhead();") in src


def test_drive_cancels_a_park_not_yet_made():
    assert "c.parkWhenStopped = false; c.parkAskT = null;   // (drive on cancels a park not yet made)" in DRIVE.read_text()
