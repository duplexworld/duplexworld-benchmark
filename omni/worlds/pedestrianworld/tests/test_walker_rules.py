# tests of the pure walker rules copied from the original Midtown world (src/call/walker_rules.py), 
"""Offline, nothing billed. Written after the original Midtown world's ``test_corner_stops.py`` pure tests, for the rules this world keeps."""
from pedestrianworld.call import walker_rules as W


def test_echo_of_is_the_agents_words_said_back():
    said = "Turn right now onto East 47th Street.(No speech required.)"
    assert W.echo_of(said, "Turn right now onto East 47th Street.")
    assert W.echo_of("Walk to the corner and turn right.", "Okay. Walk to the corner and turn right.")
    assert not W.echo_of("Walk to the corner and turn right.", "Okay, I'm at the corner.")
    assert not W.echo_of("Hi", "Hi there")          # under 4 words is never an echo


def test_directs_needs_a_way_a_side_or_a_distance():
    for t in ("Walk to the corner.", "Head toward Lexington.", "Please start by walking.", "Turn left.", "Cross the street."):
        assert W.directs(t), t
    assert not W.directs("Let me look that up for you.")
    assert not W.directs("Sure.(Keep walking is not said.)")    # a note to itself in brackets is not directing


def test_tool_talk_is_never_said_as_it_is():
    assert W.refused_move_line("Sorry, I can't move in the direction you asked.", None) == ""
    assert W.refused_move_line("Okay. I can't turn here, there's no corner ahead.", "There is a parked car in the way.") == \
        "Okay. I can't go that way, there's a car in the way."
    assert W.refused_move_line("I'm at the corner.", None) is None
    assert W.person_words("a fence is ahead") == "I can't go that way, there's a fence in the way."


def test_clear_go_is_a_way_or_a_place_never_a_question_or_a_stop():
    assert W.clear_go("Continue straight. Stop here.") == ["Continue straight."]
    assert W.clear_go("Proceed to the cafe.") == ["Proceed to the cafe."]
    assert W.clear_go("Shall we go to the pharmacy first?") == []
    assert W.clear_go("Wait for the light.") == []


def test_asked_and_stage_words():
    assert W.ASKED_RX.search("Should we go to the pharmacy first?")
    assert W.ASKED_RX.search("Are you ready to go?")
    assert not W.ASKED_RX.search("Walk to the corner.")
    assert W.stage_words("Take me to the Whitcomb Pharmacy, please") == {"whitcomb", "pharmacy"}


def test_go_straight_is_never_a_turn():
    # the project's ruling : "go straight and cross" walks the next corner and crosses
    for t in ("Go straight and cross East 44th Street.", "Continue straight ahead.", "Keep walking straight on.", "Head straight across."):
        assert W.STRAIGHT_RX.search(t) and not W.SIDE_RX.search(t), t
    for t in ("Turn left and keep walking.", "Go straight, then turn right.", "Turn around."):
        assert not (W.STRAIGHT_RX.search(t) and not W.SIDE_RX.search(t)), t
    assert W.THEN_TURN_RX.search("Turn around first, then turn left and cross 45th Street.").group(1) == "left"
    assert W.CROSS_THEN_TURN_RX.search("Cross 45th Street, then turn right.").group(1) == "right"
    assert not W.THEN_TURN_RX.search("Go straight and cross.")


def test_arrival_words_are_tight():
    assert W.arrival_said("Okay. You have arrived at the cafe. Enjoy.") == "You have arrived at the cafe."
    assert W.arrival_said("It's right here on your left.") is not None
    for t in ("The cafe is just ahead on your left.", "You will arrive in two minutes.", "Are we there yet?", "Keep going, you are almost there."):
        assert W.arrival_said(t) is None, t
