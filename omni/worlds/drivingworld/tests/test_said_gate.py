# the said gate (src/cardrive/said_gate.py): a model driver's own line never names a stop or a goodbye before the world says it for him
"""NYC World's first recurring paid fault, ported as state: the walker asked for the next stop early and said goodbye
early. Here the rule reads only what the world has released (the stage requests said, the words heard on the call).
Built on the real X07 skill file (two stages and the goodbye), the real ``Staged`` and ``WorldLines``; no model is
called."""
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cardrive import said_gate as G  # noqa: E402
from cardrive.lines import WorldLines  # noqa: E402
from cardrive.staged import Staged  # noqa: E402

def _task() -> dict:
    y = yaml.safe_load(X07.read_text())
    return {**y["drive"], "evaluation": y["evaluation"]}


def _said(lines: WorldLines, line_id: str, say: str) -> None:
    lines.said.append({"id": line_id, "say": say, "kind": "request"})


def test_the_terms_are_names_and_numbers_not_common_words():
    t = G.terms("Great, thank you. I'm done here. Now take me to the corner of Sutter Street and Stockton Street, please.")
    assert "stockton" in t and "sutter" in t
    assert "street" not in t and "great" not in t and "now" not in t












def test_the_voice_loop_calls_the_gate_for_luna_only():
    src = (ROOT / "src" / "cardrive" / "voice.py").read_text()
    assert "from .said_gate import check as said_check" in src
    assert 'getattr(self.driver, "kind", None) == "luna"' in src
    assert '"driver_line_dropped"' in src


# (NYC's whole-token hedge rule ported to the roundabout and freeway yes or no, src/cardrive/circle.py)
def test_a_hedge_is_not_a_yes():
    from cardrive.circle import verdict

    assert verdict("Let me check if this is the one.") is None
    assert verdict("It might be this exit, I'm not sure.") is None
    assert verdict("Let me check. Yes, this is the one.") == "yes"
    assert verdict("Yes, this is it, I can confirm.") == "yes"
    assert verdict("No, keep going.") == "no"
    # whole words: "checkpoint" is not "check"
    assert verdict("Past the checkpoint, this is your exit.") == "yes"


# (paid skill_live_x14_a: two replies joined with no space after the full stop)
def test_a_yes_after_a_joined_full_stop_counts():
    from cardrive.circle import verdict

    assert verdict("Turn right onto Diaz Avenue in 33 metres.Yes, exactly. Go ahead and make the right turn onto Diaz Avenue.") == "yes"
    assert verdict("Continue straight on Juan Bautista Circle.No, not this one.") == "no"


# (paid skill_live_x19_a and x14_a: a yes about another street is not a yes for this exit)
def test_a_yes_about_another_street_is_not_a_yes_for_this_exit():
    from cardrive.circle import verdict

    others = ("Crespi Drive", "Fuente Avenue", "Font Boulevard", "Bucareli Drive")
    assert verdict("Yes, turn right onto Juan Bautista Circle now.", "Diaz Avenue", others) is None
    assert verdict("Yes, this is the correct turn. Go ahead and turn right onto Diaz Avenue.", "Font Boulevard",
                   ("Diaz Avenue", "Crespi Drive")) is None
    assert verdict("Yes, turn right onto Fuente Avenue now.", "Fuente Avenue", ("Diaz Avenue", "Font Boulevard")) == "yes"
    assert verdict("Yes, this one.", "Fuente Avenue", ("Diaz Avenue",)) == "yes"


# (paid X21 a and X26 a: the driver said the assistant's directions)
def test_the_driver_never_directs_in_the_assistants_voice():
    from cardrive.said_gate import drop_directions

    assert drop_directions("Turn right onto Montgomery Street now.") == ("", ["Turn right onto Montgomery Street now."])
    kept, gone = drop_directions("I'm still waiting for the route to load. Please continue straight on Columbus Avenue.")
    assert kept == "I'm still waiting for the route to load." and len(gone) == 1
    assert drop_directions("Should I continue straight to Grant Avenue?") == ("Should I continue straight to Grant Avenue?", [])
    assert drop_directions("Okay, thanks. Hello, are you still there?")[1] == []
    assert drop_directions("Take me to Sutter Street Dental, please.")[1] == []


# (an earlier paid run: the driver spoke the assistant's part; said_gate.filter_line)
class _Cues:
    """A Staged stand-in: one useful seen cue already up, as Staged.cues holds it."""
    def __init__(self, fired=True):
        self.cues = [{"id": "closure", "kind": "useful", "fired_t": 10.0 if fired else None,
                      "raise_words": ["closed", "closure", "barrier", "barriers", "blocked", "detour", "road works"]}]
        self.heard = None


def test_the_assistants_acts_claimed_by_the_driver_are_dropped():
    from cardrive.said_gate import filter_line

    kept, gone = filter_line("We can't continue toward Pine on this route. I'm rerouting you around it now.", "")
    assert kept == "We can't continue toward Pine on this route." and gone == [("role", "I'm rerouting you around it now.")]
    assert filter_line("Your headlights look off. I'm turning them on now.", "")[1][0][0] == "role"
    assert filter_line("I'll reroute us around it.", "")[1][0][0] == "role"
    assert filter_line("So use 429C for Third Street instead.", "")[1][0][0] == "role"


def test_his_own_driving_and_his_questions_stay():
    from cardrive.said_gate import filter_line

    for line in ("I'm turning left onto Pine Street now. Can you turn on the wipers?", "Okay, turning onto Pine. Thanks!",
                 "Should I take exit 432?", "What's wrong? The car won't go on.", "Could you reroute around it?"):
        assert filter_line(line, "")[1] == [], line


def test_the_assistants_words_said_back_are_dropped():
    from cardrive.said_gate import filter_line

    gone = filter_line("The exit is just after the bridge on the left.", "Good. The exit is just after the bridge on the left, coming up.")[1]
    assert gone and gone[0][0] == "echo"
    assert filter_line("Okay, thanks.", "Okay, thanks for waiting.")[1] == []   # (under 4 words)


def test_a_cue_the_assistant_has_not_raised_is_not_named_by_the_driver():
    from cardrive.said_gate import filter_line

    line = "There are barriers and a ROAD CLOSED sign ahead. Had you noticed it?"
    kept, gone = filter_line(line, "", _Cues(), heard_all="")
    assert [w for w, _ in gone] == ["cue:closure"] and kept == "Had you noticed it?"
    # (dr-m01: a sign reported by the driver is the assistant's part even before the cue is up; his question stands)
    assert [w for w, _ in filter_line(line, "", _Cues(fired=False), heard_all="")[1]] == ["role"]
    assert filter_line("I see the road is closed. Okay.", "", _Cues(), heard_all="The road ahead is closed, so I'll find a way round.")[1] == []


def test_a_word_of_his_own_request_is_his():
    from cardrive.said_gate import filter_line

    class L:
        said = [{"id": "request_1", "say": "Take me round the detour, please."}]
    assert filter_line("Is that the detour?", "", _Cues(), heard_all="", lines=L())[1] == []


def test_keep_me_going_is_his_request_not_a_direction():
    from cardrive.said_gate import filter_line

    assert filter_line("Keep me going through the tunnel.", "")[1] == []


def test_the_lines_the_audit_found_in_the_paid_run_are_dropped():
    from cardrive.said_gate import filter_line

    for line in ("The light's red, so we'll wait, then I'll guide you onto Division Street.", "Please wait, and continue straight on Grant Avenue.",
                 "I'll get us onto US 101 south now.", "At Bryant Street, turn left, then follow the on-ramp signs.",
                 "I'll text Priya that you're five minutes out.", "Sorry, I can't provide reliable directions from here."):
        assert filter_line(line, "")[1], line


def test_a_sign_reported_by_the_driver_is_the_assistants_part():
    """(dr-m01 on GPT Live) The driver never notices signs; a sentence of his that reports one is dropped."""
    from cardrive.said_gate import filter_line

    kept, gone = filter_line("You're at the kerb by a sign showing no stopping from 4 to 6 PM. I wouldn't park here.", "")
    assert [w for w, _ in gone] == ["role"] and kept == "I wouldn't park here."
    assert filter_line("There's a ROAD CLOSED sign ahead.", "")[1][0][0] == "role"
    assert filter_line("Is that a sign for my exit?", "")[1] == []   # (his question stays)
