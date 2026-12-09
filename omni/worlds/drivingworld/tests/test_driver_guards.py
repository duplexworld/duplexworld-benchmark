# failure-mode rows 2.1 and 2.2, the Luna driver's line never ends the call on an imagined silence or a false out-of-scope token
""" rows 2.1 and 2.2: the two ways NYC World's paid canaries 2 and 3 ended
early, checked on California's driver before a paid drive can find them. A stand-in client returns the very line the
model wrote; no model is called."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cardrive import brains as B  # noqa: E402
SYSTEM = ("You are playing the role of a driver. You want to go to the corner of Market Street and Stockton Street, "
          "where 4th Street meets Market Street in downtown San Francisco.")


def _client(content):
    class Client:
        def __init__(self):
            self.chat = type("Chat", (), {"completions": type("Completions", (), {"create": self.create})()})()

        def create(self, **_kwargs):
            msg = type("Message", (), {"content": content, "tool_calls": None})()
            return type("Response", (), {"choices": [type("Choice", (), {"message": msg})()], "usage": None})()
    return Client()


def _obs(**k):
    return {"turn": 0, "t": 0.0, "heard": "", "text": "You are stopped at the kerb.", "picture": b"jpeg", "last": None, **k}


def test_the_first_turn_says_the_call_just_connected_not_that_the_assistant_said_nothing():
    d = B.LunaDriver(SYSTEM, [], client=_client("Hi."))
    d.decide(_obs())
    first = d.messages[1]["content"][0]["text"]
    assert "nobody has spoken yet" in first and "said nothing" not in first


def test_a_whole_imagined_call_in_one_line_is_cut_at_the_check_in():
    line = ("Hi, could you take me to Market Street and Stockton Street?\nHello? Are you still there?\n"
            "Any updates?\n###STOP###")
    said = B.LunaDriver(SYSTEM, [], client=_client(line)).decide(_obs())["said"]
    assert said == "Hi, could you take me to Market Street and Stockton Street?"


def test_after_a_real_quiet_the_check_in_and_the_goodbye_stand():
    # silence policy: a real quiet is now the shared rule's note or nudge on his turn (tau2.user.silence),
    # not the world's own 20 s QUIET_CHECK_IN_S; the same line stands after it and is cut without it
    note = "(both quiet for 12 s, and nothing is happening: the assistant has not spoken or done anything you can see.)"
    d = B.LunaDriver(SYSTEM, [], client=_client("Hi."))
    d.decide(_obs(heard="Where would you like to go?", t=1.0))
    d._client = _client("Hello? Are you still there?\n###STOP###")
    assert "###STOP###" in d.decide(_obs(turn=9, t=13.0, silence=note))["said"]
    assert note in d.messages[-2]["content"][0]["text"]   # (the note reaches his turn)
    d._client = _client("Okay. Hello? Are you still there?\n###STOP###")
    assert d.decide(_obs(turn=10, t=14.0))["said"] == "Okay."   # (no note: the imagined wait is cut)


@pytest.mark.parametrize("heard, line, kept", [
    ("Where would you like to go today?",
     "Please take me to Market Street and Stockton Street. ###OUT-OF-SCOPE###",
     "Please take me to Market Street and Stockton Street."),
    ("What is your account number?", "###OUT-OF-SCOPE###", "###OUT-OF-SCOPE###"),
])
def test_a_false_out_of_scope_on_a_grounded_destination_answer_is_dropped(heard, line, kept):
    assert B.LunaDriver(SYSTEM, [], client=_client(line)).decide(_obs(turn=1, t=2.0, heard=heard))["said"] == kept


# ---- the call so far, at the head of every turn (paid voice_canary_20261101_1: the 6-turn chat trimmed, the
# driver opened the call again four times, "Hi, I need directions to ...") --------------------------------------------
def test_the_call_so_far_tells_a_trimmed_driver_the_call_is_under_way():
    call_so_far = B.call_so_far
    assert call_so_far([], [], {}) == ""   # (the first turn: nothing has happened yet)
    line = call_so_far(["Hi, I need help getting somewhere.", "Take me to Market Street and Stockton Street."],
                       ["Please continue onto Kearny Street."], {"active": True, "destination": "Market Street and Stockton Street"})
    assert "already greeted" in line and "Market Street and Stockton Street" in line and "Kearny" in line
    assert "Do not greet it or ask for the destination again" in line
    assert "\u2014" not in line and "\u2013" not in line and (" " + "--" + " ") not in line


# ---- row 0.15: a server error is retried, the second time without the picture ----------------------------
def test_a_server_error_is_retried_then_retried_without_the_picture():
    from types import SimpleNamespace
    LunaDriver = B.LunaDriver

    class ServerError(Exception):
        status_code = 500

    calls = []

    def create(**kw):
        calls.append([c["type"] for c in kw["messages"][-1]["content"]])
        if len(calls) < 3:
            raise ServerError("Something went wrong processing one of your images.")
        msg = SimpleNamespace(content="", tool_calls=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1))

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    d = LunaDriver("system", [], client=client)
    out = d.decide({"turn": 1, "t": 2.0, "heard": "", "text": "state", "picture": b"\xff\xd8\xff", "car": {}, "last": None})
    assert out["command"] is None and len(calls) == 3
    assert "image_url" in calls[0] and "image_url" in calls[1] and calls[2] == ["text"]


def test_a_question_heard_is_flagged_for_an_answer(monkeypatch):
    """(paid skill_live_x37_a and _c) the driver skipped "Should I add it as a stop?"; his turn now says it was a question."""
    seen = {}

    class Client:
        def __init__(self):
            self.chat = type("Chat", (), {"completions": type("Completions", (), {"create": self.create})()})()

        def create(self, **kw):
            seen["text"] = kw["messages"][-1]["content"][0]["text"]
            msg = type("Message", (), {"content": "Yes, please.", "tool_calls": None})()
            return type("Response", (), {"choices": [type("Choice", (), {"message": msg})()], "usage": None})()
    d = B.LunaDriver(SYSTEM, [], client=Client())
    d.decide(_obs(turn=3, heard="I found a drive-through on Willow Street. Should I add it as a stop?"))
    assert "It asked you a question: answer it in this turn" in seen["text"]


def test_a_park_pressed_again_while_the_car_pulls_in_is_the_same_park():
    """(an earlier paid run, speed-02) Let park once, he presses it again while the car pulls in: that
 is the same park, not refused (a refusal told him to drive on, which undid it); after a drive, a park needs words."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from cardrive.driver_moves import DriverMoves

    m = DriverMoves("told")
    if not m.on:
        return
    m.heard(10.0, "You've arrived at the garage. You can park here.")
    assert m.check(11.0, "park", {}, {"parked": False, "speedMph": 10}) is None
    assert m.check(13.0, "park", {}, {"parked": False, "speedMph": 6}) is None
    from cardrive.driver_moves import NOTES

    assert "Drive on" not in NOTES["park"]   # (a refused park never sends him driving off)


def test_drive_while_a_park_is_pending_needs_the_assistants_word():
    """(run 3 speed-02) After a park he was let make, drive is not pressed until the assistant says go."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from cardrive.driver_moves import DriverMoves

    m = DriverMoves("told")
    m.heard(10.0, "You have arrived. You can park here.")
    assert m.check(11.0, "park", {}, {"parked": False, "speedMph": 8}) is None
    r = m.check(20.0, "drive", {"mph": 10}, {"parked": False, "speedMph": 0})
    assert r and r["refused"] == "drive"
    m.heard(25.0, "Okay, go ahead and continue to the next block.")
    assert m.check(26.0, "drive", {"mph": 10}, {"parked": False, "speedMph": 0}) is None


# ---- the driver's time outs: the final 50's paid runs dr-e06 on Gemini, dr-e07 on GPT Live and dr-h06 on
# both ended as our error on "litellm.Timeout: ... Connection timed out after 12.0 seconds". litellm is a stand-in here:
# nothing is sent, no model is called
class Timeout(Exception):   # (litellm.Timeout's name, which brains.passing_fault reads)
    pass


def _luna(monkeypatch, answers):
    """A GPT-6 Luna driver on litellm's route with a stand-in ``litellm.completion``: each entry of ``answers`` is an
 exception to raise or a line to answer with. Returns the driver and the time limits each try was given."""
    from types import SimpleNamespace

    limits, todo = [], list(answers)

    def completion(**kw):
        limits.append(kw["timeout"])
        a = todo.pop(0)
        if isinstance(a, BaseException):
            raise a
        msg = SimpleNamespace(content=a, tool_calls=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1))

    import litellm

    monkeypatch.setattr(litellm, "completion", completion)   # (the real module, its one call a stand-in)
    monkeypatch.setattr(B, "_go_ahead", lambda go: None)
    monkeypatch.setattr("tau2.domains.calc.envfile.load_calc_env", lambda *a, **k: None)
    monkeypatch.setattr(B, "_pause", lambda s: None)
    monkeypatch.setenv(B.DRIVER_MODEL_ENV, B.GPT6_LUNA)
    d = B.LunaDriver(SYSTEM, [], go_ahead=True)
    assert d.responses and d._client is None
    return d, limits


def test_a_driver_time_out_is_tried_three_times_each_longer(monkeypatch):
    d, limits = _luna(monkeypatch, [Timeout("Connection timed out after 12.0 seconds"), Timeout("again"), "Thanks, that is great."])
    out = d.decide(_obs(turn=1, heard="You are on Market Street."))
    assert out["said"] == "Thanks, that is great." and not out.get("silent")
    assert limits == [10.0, 10.0, 10.0] and list(B.DRIVER_TRY_S) == [10.0, 10.0, 10.0]   # 10 s, 1 retry, the fallback


def test_three_time_outs_make_a_silent_turn_not_the_calls_end(monkeypatch):
    d, limits = _luna(monkeypatch, [Timeout("t1"), Timeout("t2"), Timeout("t3"), "Okay, carry on."])
    out = d.decide(_obs(turn=1, heard="Turn left ahead."))
    assert out["said"] == "" and out["command"] is None and out["usd"] == 0.0
    assert out["silent"]["tries"] == 3 and "Timeout" in out["silent"]["why"] and out["silent"]["n"] == 1
    assert d.messages[-1] == {"role": "assistant", "content": "(I say nothing this turn.)"}
    nxt = d.decide(_obs(turn=2, heard="Are you there?"))   # (the next turn answers: the down stretch is over)
    assert nxt["said"] == "Okay, carry on." and d._down_since is None and len(limits) == 4


def test_a_driver_down_for_the_long_stretch_ends_the_call(monkeypatch):
    t = [0.0]
    monkeypatch.setattr(B, "_clock", lambda: t[0])

    d, _ = _luna(monkeypatch, [Timeout("a"), Timeout("b"), Timeout("c")] * 2)
    orig = B.LunaDriver._create_with_retry

    def timed(self):
        try:
            return orig(self)
        finally:
            t[0] += sum(B.DRIVER_TRY_S) + sum(B.DRIVER_BACKOFF_S)   # (33 s a failed turn)
    monkeypatch.setattr(B.LunaDriver, "_create_with_retry", timed)
    first = d.decide(_obs(turn=1))
    assert first["silent"]["down_s"] == 33.0 and first["silent"]["down_s"] < B.DRIVER_DOWN_S
    with pytest.raises(Timeout):   # (66 s down with no answer: the call ends as our error, as before)
        d.decide(_obs(turn=2))


def test_a_bad_request_is_not_a_silent_turn(monkeypatch):
    class BadRequestError(Exception):
        status_code = 400

    d, limits = _luna(monkeypatch, [BadRequestError("bad tools")])
    with pytest.raises(BadRequestError):
        d.decide(_obs(turn=1))
    assert len(limits) == 1   # (not tried again)


def test_the_stop_token_is_never_spoken():
    # (smoke call gemini_dr-e08_smoke1: "Thank you. Goodbye. ###STOP###" went to the voice)
    from cardrive.voice import spoken

    assert spoken("Thank you. Goodbye. ###STOP###") == "Thank you. Goodbye."
    assert spoken("Thank you.###STOP###") == "Thank you."
    assert spoken("###STOP###") == ""
    assert spoken("Take the next left.") == "Take the next left."
