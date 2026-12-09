# [lab_duplex] new the agent opens the call, the user answers (screen_user.opening agent; tau2.opening)
"""Run with the lab harness first on the path: PYTHONPATH=lab_duplex/harness/src python -m pytest -q
lab_duplex/worlds/computeruseworld/tests/test_user_agent_opens.py

the agent starts the conversation ("Hi! How can I help you today?"), as in tau2-bench and
DuplexWorld, which also gives the user time. With ``opening: agent``:
- her prompt's opening bullet says the agent greets first and she answers with a hello and her first request;
- she does not open; she answers the greeting through the normal reply policy;
- when no agent speech came within ``agent_opening_wait_s`` she opens as before and ``agent_opening_missed`` is logged.
With the section off (every call before) nothing changes. The setting is the world's top-level ``agent_opening``;
the tests flip her side with the ``opening`` override.
"""

from cuw_user_kit import Driver, ScriptedLine, build_user, reply

from computeruseworld.user.build import AGENT_OPENS_USER_LINE, USER_OPENS_LINE
from computeruseworld.user.screen_user import OPENING_NOTE

SID = "calc_m3"
GREETING = "Hi! How can I help you today?"


def _user(opening, line=None, **more):
    line = line or ScriptedLine([reply("Hi, could you fill in the Hours to resolve column, please?")])
    user, state, _ = build_user(SID, line, overrides={"opening": opening, **more})
    return user, state, line


def _first_request_tick(d):
    for t in d.ticks:
        if any(e["kind"] == "user_plan_request" for e in t.events):
            return t.k
    return None


def _has_opening_note(line):
    return any(OPENING_NOTE in str(m.get("content")) for c in line.calls for m in c["messages"])


def test_prompt_bullet_swapped_only_when_the_agent_opens():
    user, _, _ = _user("agent")
    sp = user.prompts.system_prompt
    assert sp.count(AGENT_OPENS_USER_LINE) == 1 and USER_OPENS_LINE not in sp
    changes = user.prompts.manifest["user_system_sent"]["changes"]
    assert any("opening agent" in c for c in changes)
    user2, _, _ = _user("user")
    assert user2.prompts.system_prompt.count(USER_OPENS_LINE) == 1 and AGENT_OPENS_USER_LINE not in user2.prompts.system_prompt


def test_user_opens_as_before_with_opening_user():
    user, state, line = _user("user")
    d = Driver(user, state)
    d.run(15)
    k = _first_request_tick(d)
    assert k is not None and k <= 6  # opening_wait_s 1.0
    assert _has_opening_note(line)
    assert not d.events("agent_opening_missed")


def test_she_waits_for_the_greeting_and_answers_it():
    user, state, line = _user("agent")
    d = Driver(user, state)
    d.run(4)  # the kickoff and the model's first audio take about 1 s
    d.run(12, heard=GREETING)  # the agent greets for 2.4 s
    d.run(20)  # then silence: she answers
    k = _first_request_tick(d)
    # the greeting ends at tick 16; she answers after Tau Voice's other-side wait (1 s), not her 6 s fallback
    assert k is not None and 17 <= k <= 22, k
    assert not _has_opening_note(line)
    assert not d.events("agent_opening_missed")
    heard = " ".join(str(m.get("content")) for m in line.calls[0]["messages"])
    assert "How can I help you today" in heard


def test_she_answers_the_scripted_greeting_played_at_t0():
    """2026-11-07: scripted mode. The harness plays the agent's recorded greeting from the first tick (1.6 s
 here); she answers after it ends, through the same reply wait, with no fallback and no opening note."""
    user, state, line = _user("agent")
    d = Driver(user, state)
    d.run(8, heard=GREETING)  # ticks 0 to 7: the greeting from the call start
    d.run(20)
    k = _first_request_tick(d)
    assert k is not None and 9 <= k <= 14, k
    assert not _has_opening_note(line) and not d.events("agent_opening_missed")


def test_her_answer_follows_the_greeting_end_not_the_call_start():
    """Regression (found): with the own-silence count started at 0 she always answered at 5.2 s,
 however early the greeting ended. She has not spoken yet, so only the wait after the agent applies."""
    user, state, _ = _user("agent")
    d = Driver(user, state)
    d.run(2)
    d.run(6, heard=GREETING)  # greeting ends at tick 8 (1.6 s)
    d.run(20)
    k = _first_request_tick(d)
    assert k is not None and 9 <= k <= 14, k


def test_fallback_when_the_agent_never_greets():
    user, state, line = _user("agent")
    d = Driver(user, state)
    d.run(70)  # 14 s, past the 12 s fallback (was 40 ticks for 6 s)
    k = _first_request_tick(d)
    assert k is not None and k >= 59, k  # agent_opening_wait_s 12.0 at 200 ms ticks (6.0 until)
    assert _has_opening_note(line)
    missed = d.events("agent_opening_missed")
    assert len(missed) == 1 and missed[0]["wait_s"] == 12.0


def test_a_shorter_fallback_wait_is_honoured():
    user, state, line = _user("agent", agent_opening_wait_s=3.0)
    d = Driver(user, state)
    d.run(25)
    k = _first_request_tick(d)
    assert k is not None and 14 <= k <= 20, k
    assert d.events("agent_opening_missed")


def test_world_config_turns_it_on():
    from pathlib import Path

    import yaml

    doc = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "world.yaml").read_text())
    assert doc["agent_opening"] == {"enabled": True, "text": "Hi! How can I help you today?", "user_fallback_s": 12.0,
                                    "mode": "prompted"}  # the agent greets first by itself, no recorded greeting
    assert "opening" not in doc["screen_user"]  # one setting, at the top level


def test_her_settings_follow_the_world_section():
    user, _, _ = build_user(SID, ScriptedLine([]))
    assert user.settings.opening == "agent" and user.settings.agent_opening_wait_s == 12.0
