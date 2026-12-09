# the walker's move gate and line filters after the merge (steps 5a to 5d): go straight is never a turn, no filter drops a fixed line, the stop reflex, the replay over every saved agent line
"""Offline, nothing billed. The replay test reads the saved calls under the experiments folder and skips when it is not here."""
import os
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from pedestrianworld.call import walker_rules as WR
from pedestrianworld.call.episode import CHECK_IN_WAY, Episode, moves_said, stop_now

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENTS = Path(os.environ.get("PEDESTRIANWORLD_EXPERIMENTS", str(Path(__file__).resolve().parents[1] / "experiments"))) / "scenarios"


def _ep(at_kerb=False, walking=False):
    rows = []
    ep = SimpleNamespace(walker=SimpleNamespace(at_kerb=lambda: at_kerb, walking=walking), event=lambda k, **r: rows.append((k, r)), rows=rows)
    return ep


@pytest.mark.parametrize("said", ["Go straight and cross East 44th Street.", "Continue straight ahead.", "Keep walking straight on.", "Walk straight to the next corner."])
def test_go_straight_is_never_a_turn(said):
    # the project's ruling : a turn left or right made on "go straight" is the walk, or the crossing
    ep = _ep(at_kerb=True)
    out = Episode._take_the_move(ep, [("turn", {"direction": "left"})], said)
    assert out and all(n != "turn" for n, _ in out), out
    assert out[0][0] == ("cross" if "cross" in said.lower() else "walk")
    assert ep.rows and ep.rows[0][0] == "walker_move_taken"


def test_a_turn_the_agent_said_is_still_made():
    ep = _ep()
    assert Episode._take_the_move(ep, [("turn", {"direction": "left"})], "Turn left and walk to the corner.") == [("turn", {"direction": "left"})]
    assert Episode._take_the_move(ep, [("turn", {"direction": "right"})], "Go straight, then turn right.") == [("turn", {"direction": "right"})]


def test_turn_around_then_turn_is_both_turns_and_a_stop_against_a_go_is_not_made():
    ep = _ep()
    out = Episode._take_the_move(ep, [("turn", {"direction": "around"})], "Turn around first, then turn left and cross 45th Street.")
    assert out == [("turn", {"direction": "around"}), ("turn", {"direction": "left"})]
    assert Episode._take_the_move(ep, [("stop", {})], "Continue straight for about a block.") == [("walk", {})]
    assert Episode._take_the_move(_ep(walking=True), [("stop", {})], "Continue straight for about a block.") == []
    assert Episode._take_the_move(ep, [("stop", {})], "Stop here, you have arrived.") == [("stop", {})]
    ep2 = _ep()
    Episode._take_the_move(ep2, [("walk", {})], "Cross 45th Street, then turn right.")
    assert ep2._after_cross == "right"


def test_no_filter_drops_the_corner_the_arrival_or_the_thanks_line():
    # the fixed lines are the plot's, and the model-line filters (echo, tool talk) leave every one of them as it is anyway
    lines = ["Okay, I'm at 3rd Avenue and East 45th Street. Where should I go next?",
             "Okay, I've crossed. I'm now on the far side, at Park Avenue and East 46th Street. Where should I go next?",
             "I'm at Pemberton Cafe, thank you!", "Okay, I'm at Pemberton Cafe. Is this it?", "Okay, I'm at the corner.", "Okay, I'm across.",
             "There's a barrier here, the sidewalk is closed.", "Okay, I've turned around. Which way now?", CHECK_IN_WAY, "Bye!"]
    for line in lines:
        for agent in ("", "Walk to the corner and turn right.", line, "You have arrived at Pemberton Cafe."):
            got = Episode._own_line(line, agent, "")
            if agent == line:
                assert got == ("" if WR.echo_of(line, line) else line)   # the agent's own words (4 words or more) said back: a model line only
            else:
                assert got == line, (line, agent, got)
    from pedestrianworld.call.task import load_task

    task = load_task(ROOT / "config" / "scenarios" / "ped_m08.yaml")
    assert task.thanks and Episode._own_line(task.thanks, "Walk to the corner.", "") == task.thanks


def test_a_model_line_in_the_tools_words_is_never_said_as_it_is():
    assert Episode._own_line("Sorry, I can't move in the direction you asked.", "Walk on.", "") == ""
    assert Episode._own_line("I can't turn here, there's no corner ahead.", "Turn left.", "You cannot go on this way.") == "I can't go on this way."
    assert Episode._own_line("Turn right now onto East 47th Street.", "Turn right now onto East 47th Street.", "") == ""


def test_the_stop_reflex_is_a_whole_sentence_stop_only():
    for t in ("Stop.", "Stop here.", "Stop now!", "Please stop.", "Stand still.", "Stay here.", "Wait here.", "Wait there."):
        assert stop_now(t), t
    for t in ("Hold on, let me check.", "Wait, which way are you facing?", "Hold on.", "Wait.", "Wait for the light.", "Stop before the crossing."):
        assert not stop_now(t), t


def test_standing_the_check_in_is_always_which_way():
    ep = SimpleNamespace(move_told=True, walker=SimpleNamespace(walking=False), cfg={}, event=lambda *a, **k: None)
    assert Episode.check_in_line(ep, SimpleNamespace(id="ST1", still_say="Are we nearly there?")) == CHECK_IN_WAY


def _old_moves_said(text):
    """The gate before the merge ( (d)): the same words, no bracket stripping."""
    from pedestrianworld.call.user import moves_in

    return bool(moves_in(text or "")) or bool(re.search(r"\b(go|head|move|step|follow|walk\w*|proceed|keep|take a|make a|bear|continue|turn)\b", text or "", re.I))

