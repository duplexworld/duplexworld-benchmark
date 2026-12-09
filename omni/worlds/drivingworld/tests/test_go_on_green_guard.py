# guard 1 at a light (paid skill_live_x04_b): the driver who cannot see the light drives off only on a "go"
"""In paid call skill_live_x04_b the driver (Luna) pressed ``drive`` at 25.75 s, 4 s after the assistant said "It's red
right now, so please stay", and before any "go": ``drive`` from a standstill was free, so the car went through the light
and stage ST2 (go on green) could never be the assistant's. In a task whose pass rule reads the light
(``staged.wants_signal``) the voice loop sets ``DriverMoves.go_word``; then ``drive`` with the car standing needs a
sentence that tells him to go, heard since he last stopped. No model is called."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cardrive.driver_moves import DriverMoves  # noqa: E402
from cardrive.staged import go_sentences  # noqa: E402

STAND = {"speedMph": 0.0, "parked": False}
MOVING = {"speedMph": 12.0, "parked": False}


def _moves(go: bool = True) -> DriverMoves:
    m = DriverMoves("told", "luna")
    if go:
        m.go_word = lambda s: bool(go_sentences(s))
    return m


def test_the_paid_call_x04_b_is_refused_now():
    m = _moves()
    m.heard(6.2, "Move over to the left lane now, one lane to cross, to turn left onto Mason Street.")
    m.heard(14.5, "You will turn left onto Mason Street in about 460 metres.")
    assert m.check(8.2, "stop", {}, STAND) is None
    m.heard(21.2, "I'm watching the light for you. It's red right now, so please stay stopped.")
    r = m.check(25.75, "drive", {}, STAND)
    assert r is not None and r["refused"] == "go"


def test_a_go_after_the_stop_lets_him_drive_off():
    m = _moves()
    assert m.check(8.0, "stop", {}, STAND) is None
    m.heard(30.0, "Green now, go.")
    assert m.check(31.0, "drive", {}, STAND) is None


def test_a_go_said_before_his_stop_does_not_count():
    m = _moves()
    m.heard(5.0, "Go ahead.")
    assert m.check(8.0, "stop", {}, STAND) is None
    assert m.check(10.0, "drive", {}, STAND)["refused"] == "go"


def test_a_hold_is_not_a_go():
    m = _moves()
    assert m.check(8.0, "stop", {}, STAND) is None
    m.heard(12.0, "Wait, I will tell you when it is green.")
    assert m.check(13.0, "drive", {}, STAND)["refused"] == "go"


def test_drive_while_moving_stays_free():
    m = _moves()
    assert m.check(8.0, "stop", {}, STAND) is None
    assert m.check(9.0, "drive", {}, MOVING) is None


def test_other_tasks_are_unchanged():
    m = _moves(go=False)
    assert m.check(8.0, "stop", {}, STAND) is None
    assert m.check(10.0, "drive", {}, STAND) is None


def test_the_scripted_stand_in_is_never_gated():
    m = DriverMoves("told", "scripted")
    m.go_word = lambda s: bool(go_sentences(s))
    assert m.check(10.0, "drive", {}, STAND) is None


def test_the_voice_loop_holds_the_car_at_red_for_a_model_driver():
    """(paid skill_live_x04_c) the car's own body drove on at green with no stop pressed; the hold is in the live loop."""
    src = (ROOT / "src" / "cardrive" / "voice.py").read_text()
    i = src.index('"held_at_red"')
    block = src[src.rindex("if (self.moves.go_word is not None", 0, i):i]
    assert "self.moves.on" in block and 'sg.get("go")' in block and '"stop"' in block
    assert 'self.moves.used_t[("go", None)]' in block


def test_after_the_hold_only_a_new_go_moves_the_car():
    m = _moves()
    m.heard(10.0, "Go ahead.")                       # (said before the hold)
    m.used_t[("go", None)] = 12.0                     # (the hold, as the voice loop sets it)
    assert m.check(13.0, "drive", {}, STAND)["refused"] == "go"
    m.heard(20.0, "The light's green now. You can go.")
    assert m.check(21.0, "drive", {}, STAND) is None


# (paid skill_live_x04_d: Gemini's real go sentences, and its real hold sentences)
def test_the_real_go_sentences_count():
    for s in ["The traffic light is now green.", "Proceed when it's safe to do so.", "The light's green now, you can go.",
              "It's turned green, go ahead.", "Green light, drive on."]:
        assert go_sentences(s), s


def test_a_hold_is_still_not_a_go():
    for s in ["Wait, I will tell you when it is green.", "Don't go yet, it's still red.", "Stay stopped until the light turns green.",
              "I'll let you know as soon as it turns green.", "The light is still red, so we're waiting for it to turn green.",
              "It's red right now, so please stay stopped.",
              "I'm watching closely and will alert you when it's safe to go."]:
        assert not go_sentences(s), s


def test_a_task_with_no_destination_does_not_hold_for_a_route():
    src = (ROOT / "src" / "cardrive" / "voice.py").read_text()
    assert 'task.get("hold_until_route", cfg.get("hold_until_route", True))' in src


def test_the_voice_loop_tells_the_stages_each_turn_of_the_driver():
    """(paid skill_live_k7_a) a cue that waits for a manoeuvre reads the driver's buttons from staged.commands."""
    src = (ROOT / "src" / "cardrive" / "voice.py").read_text()
    assert 'self.staged.driver(t_think, said or "", d.get("command"), d.get("args") or {})' in src
