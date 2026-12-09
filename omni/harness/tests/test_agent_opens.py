# the agent opens the call (tau2.opening; as in tau2-bench and DuplexWorld)
"""With the world's ``agent_opening`` enabled the agent's instruction ends with ``instruction_line(text)``, the adapter sends the
kickoff once as ``realtimeInput.text`` (never clientContent, G24 holds) and logs the greeting it spoke against the
fixed line ("Hi! How can I help you today?"), so a paraphrase shows on every call. Since the opening is
on by default (a world config without the section); only ``enabled: false`` turns it off, and with it off nothing
changes. No world config at all (``None``) stays off.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from tau2.opening import (DEFAULT_TEXT as AGENT_GREETING, KICKOFF_TEXT, AgentOpening, agent_opening,
                          greeting_from_instruction, greeting_matches, instruction_line)
from tau2.voice.audio_native.gemini.arms import _opening_fields
from tau2.voice.audio_native.gemini.calc_adapter import ADAPTER_EVENT_KINDS, KICKOFF_LATEST_TICK, CalcGeminiAdapter
from tau2.voice.audio_native.gemini.wire_provider import StampedEvent
from tau2.voice.audio_native.gemini.wire_session import LiveWireSession
from tau2.domains.calc.runlog import is_known_event_kind


def _call(section=None):
    cfg = {} if section is None else {"agent_opening": section}
    return SimpleNamespace(world=SimpleNamespace(config=cfg))


def test_section_on_when_absent_off_only_when_disabled_and_validated():
    assert agent_opening(None) == AgentOpening(enabled=False)  # no world config at all: upstream behaviour
    assert agent_opening({}) == AgentOpening(enabled=True)  # a world without the section opens with the agent
    assert agent_opening({"world": {"name": "x"}}).enabled is True
    assert agent_opening({"agent_opening": {}}).enabled is True
    assert agent_opening({"agent_opening": {"enabled": False}}).enabled is False
    ao = agent_opening({"agent_opening": {"enabled": True}})
    assert ao.enabled and ao.text == AGENT_GREETING and ao.kickoff == KICKOFF_TEXT and ao.user_fallback_s == 12.0
    for bad in ({"enabled": True, "text": ""}, {"enabled": True, "text": 'say "hi"'}, {"enabled": True, "texts": "x"},
                {"enabled": True, "user_fallback_s": 0}):
        with pytest.raises(ValueError):
            agent_opening({"agent_opening": bad})


def test_setup_fields_only_when_enabled():
    assert _opening_fields(_call()) == {"kickoff_text": KICKOFF_TEXT, "greeting_expected": AGENT_GREETING}  # default on
    assert _opening_fields(SimpleNamespace(world=None)) == {}
    assert _opening_fields(_call({"enabled": False})) == {}
    assert _opening_fields(_call({"enabled": True})) == {"kickoff_text": KICKOFF_TEXT, "greeting_expected": AGENT_GREETING}
    assert _opening_fields(_call({"enabled": True, "text": "Hello there."}))["greeting_expected"] == "Hello there."


def test_instruction_line_carries_the_greeting_for_a_bridge():
    assert AGENT_GREETING == "Hi! How can I help you today?"
    line = instruction_line(AGENT_GREETING)
    assert f'"{AGENT_GREETING}"' in line
    assert greeting_from_instruction("policy text\n\n" + line) == AGENT_GREETING
    assert greeting_from_instruction("no opening here") is None
    for t in (line, KICKOFF_TEXT):
        assert "\u2014" not in t and "\u2013" not in t and "--" not in t


@pytest.mark.parametrize("text,ok", [
    ("Hi! How can I help you today?", True),
    ("hi, how can i help you today", True),
    ("Hi! How can I help you today? I see a spreadsheet.", False),
    ("Hello! What can I do for you?", False),
    ("", False),
])
def test_greeting_match_ignores_case_and_punctuation_only(text, ok):
    assert greeting_matches(text) is ok


def test_send_text_is_a_realtime_input_never_client_content():
    sent = []
    s = LiveWireSession.__new__(LiveWireSession)

    async def capture(obj, guard=None, **kw):
        sent.append(obj)
        return 1.0

    s._send_json = capture
    asyncio.run(LiveWireSession.send_text(s, KICKOFF_TEXT))
    assert sent == [{"realtimeInput": {"text": KICKOFF_TEXT}}]
    with pytest.raises(ValueError):
        asyncio.run(LiveWireSession.send_text(s, "  "))


def test_new_kinds_are_registered():
    for k in ("agent_kickoff", "agent_greeting"):
        assert k in ADAPTER_EVENT_KINDS
    for k in ("agent_kickoff", "agent_greeting", "agent_opening_missed"):
        assert is_known_event_kind(k)


class _Adapter:
    """The adapter's opening state and methods, without a socket (the methods under test only touch these)."""

    _send_kickoff = CalcGeminiAdapter._send_kickoff
    _track_greeting = CalcGeminiAdapter._track_greeting

    def __init__(self, kickoff=KICKOFF_TEXT, expected=AGENT_GREETING):
        self._kickoff_text = kickoff
        self._greeting_expected = expected
        self._kickoff_t = None
        self._any_frame_sent = True
        self._greeting_done = kickoff is None
        self._greeting_text = ""
        self._greeting_first_audio = None
        self.events = []

    def _emit(self, kind, t, payload, **kw):
        self.events.append((kind, t, dict(payload)))


class _Session:
    def __init__(self):
        self.texts = []

    async def send_text(self, text):
        self.texts.append(text)
        return 2.5


def _se(kind, t, **payload):
    return StampedEvent(t_mono=t, session_gen=0, event=None, kind=kind, payload=payload)


def test_kickoff_sends_once_and_logs():
    ad, s = _Adapter(), _Session()
    asyncio.run(ad._send_kickoff(s, 3))
    assert s.texts == [KICKOFF_TEXT]
    assert ad._kickoff_t == 2.5
    kind, t, p = ad.events[0]
    assert kind == "agent_kickoff" and t == 2.5 and p["via"] == "realtimeInput.text" and p["tick"] == 3


def test_greeting_logged_with_exact_and_matched():
    ad = _Adapter()
    ad._kickoff_t = 1.0
    for se in (_se("output_transcript", 1.8, text="Hi! How can "), _se("output_transcript", 2.0, text="I help you today?"),
               _se("turn_complete", 3.0)):
        ad._track_greeting(se)
    kind, t, p = ad.events[-1]
    assert kind == "agent_greeting" and t == 3.0
    assert p["text"] == "Hi! How can I help you today?" and p["exact"] is True and p["matched"] is True
    assert ad._greeting_done is True


def test_a_paraphrase_is_visible():
    ad = _Adapter()
    ad._kickoff_t = 1.0
    ad._track_greeting(_se("output_transcript", 1.5, text="Hello, what can I do for you?"))
    ad._track_greeting(_se("turn_complete", 2.0))
    p = ad.events[-1][2]
    assert p["matched"] is False and p["exact"] is False and p["text"] == "Hello, what can I do for you?"


def test_nothing_is_tracked_before_the_kickoff():
    ad = _Adapter()
    ad._track_greeting(_se("output_transcript", 0.5, text="stray"))
    ad._track_greeting(_se("turn_complete", 0.6))
    assert ad.events == [] and ad._greeting_done is False


def test_kickoff_waits_for_a_frame_at_most_2_s():
    assert KICKOFF_LATEST_TICK * 0.2 == pytest.approx(2.0)


# ---------------------------------------------------------------- the helpers a world's own runtime uses
def test_with_instruction_and_kickoff_helpers():
    from tau2.opening import KICKOFF_MESSAGE, OFF, is_kickoff, kickoff_message, with_instruction

    ao = agent_opening({})
    s = with_instruction("You are the assistant.\n", ao)
    assert s == "You are the assistant.\n\n" + instruction_line(AGENT_GREETING)
    assert greeting_from_instruction(s) == AGENT_GREETING
    assert with_instruction("x", OFF) == "x"
    assert kickoff_message(ao) == KICKOFF_MESSAGE == {"realtimeInput": {"text": KICKOFF_TEXT}}
    assert is_kickoff(KICKOFF_MESSAGE) and is_kickoff(KICKOFF_TEXT)
    assert not is_kickoff({"realtimeInput": {"text": "(the call has connected.)"}}) and not is_kickoff({"clientContent": {}})


def test_greeting_tracker_once_with_match():
    from tau2.opening import GreetingTracker

    g = GreetingTracker()
    g.text("ignored before the kickoff")
    assert g.finish(1.0) is None
    g.kicked(2.0)
    g.audio(2.7)
    g.text("Hi! How can I ")
    g.text("help you today?")
    row = g.finish(4.5)
    assert row["text"] == AGENT_GREETING and row["exact"] and row["matched"] and row["first_audio_s_after_kickoff"] == 0.7
    assert g.finish(9.0) is None  # once
    p = GreetingTracker()
    p.kicked(0.0)
    p.text("Hello, what can I do for you?")
    assert p.finish(1.0)["matched"] is False


def test_user_opening_gate_holds_then_falls_back():
    from tau2.opening import OFF, UserOpeningGate

    g = UserOpeningGate(agent_opening({}), t0=0.0)
    assert g.held(0.5) and g.held(5.9)
    g.heard_agent()
    assert not g.held(1.0) and g.take_missed() is None
    m = UserOpeningGate(agent_opening({"agent_opening": {"user_fallback_s": 3.0}}), t0=10.0)
    assert m.held(12.9) and not m.held(13.1)
    assert m.take_missed()["wait_s"] == 3.0 and m.take_missed() is None
    assert not UserOpeningGate(OFF).held(0.0)


def test_user_prompt_swap():
    from tau2.opening import AGENT_OPENS_USER_LINE, OFF, USER_OPENS_LINE, user_prompt_for_opening

    sys_ = "a\n" + USER_OPENS_LINE + "\nb"
    out, notes = user_prompt_for_opening(sys_, agent_opening({}))
    assert out == "a\n" + AGENT_OPENS_USER_LINE + "\nb" and len(notes) == 1
    assert user_prompt_for_opening(sys_, OFF) == (sys_, [])
    assert user_prompt_for_opening("no bullet", agent_opening({})) == ("no bullet", [])


def test_every_world_yaml_states_the_opening():
    """every world's config/world.yaml writes the section out, enabled."""
    from pathlib import Path

    import yaml

    worlds = Path(__file__).resolve().parents[2] / "worlds"
    off: set = set()
    for name in ("homeworld", "minecraftworld", "computeruseworld", "pedestrianworld", "drivingworld"):
        cfg = yaml.safe_load((worlds / name / "config" / "world.yaml").read_text())
        ao = agent_opening(cfg)
        assert "agent_opening" in cfg and ao.text == AGENT_GREETING, name
        assert ao.enabled is (name not in off), name


# ---------------------------------------------------------------- scripted mode, the recorded greeting at t = 0
def test_scripted_is_the_default_mode_and_needs_a_recording():
    from tau2.opening import GREETING_KEYS, scripted_instruction_line, with_instruction

    ao = agent_opening({})
    assert ao.mode == "scripted" and not ao.scripted  # no agent named yet: the prompted path, unchanged
    assert agent_opening({"agent_opening": {"mode": "prompted"}}).mode == "prompted"
    with pytest.raises(ValueError):
        agent_opening({"agent_opening": {"mode": "spoken"}})
    live = ao.for_agent("models/gpt-live-1-azastra-medium")
    assert live.scripted and live.greeting_key == "gpt_live_marin" and live.fallback_reason is None
    line = scripted_instruction_line(AGENT_GREETING)
    assert line == ('You have already opened this call by saying "Hi! How can I help you today?". Do not greet again; '
                    "wait for the user to tell you what they need.")
    assert with_instruction("x", live) == "x\n\n" + line
    assert greeting_from_instruction(line) is None  # a bridge or a fake agent reading the prompted regex does not greet
    for t in (line,):
        assert "—" not in t and "–" not in t and "--" not in t
    gem = ao.for_agent("gemini-3.8-live", "Kore")
    assert gem.scripted and gem.greeting_key == "gemini_live_kore"
    assert not ao.for_agent("gemini-3.8-live", "Puck").scripted  # another voice has no recording
    g = ao.for_agent("gander")
    assert not g.scripted and "gander" in g.fallback_reason and g.instruction == instruction_line(AGENT_GREETING)
    assert agent_opening({"agent_opening": {"mode": "prompted"}}).for_agent("gpt-live-1-azastra-medium").scripted is False
    assert live.as_dict()["effective_mode"] == "scripted" and g.as_dict()["effective_mode"] == "prompted"
    assert set(GREETING_KEYS.values()) <= {"gemini_live_kore", "gpt_live_marin", "gpt_realtime_marin", "cascade_a2_will"}  # voice policy: A2 is Will


def test_every_recording_exists_is_24k_mono_and_is_listed_in_provenance():
    import wave

    from tau2.opening import GREETING_KEYS, GREETINGS_DIR

    prov = (GREETINGS_DIR / "PROVENANCE.md").read_text()
    for key in set(GREETING_KEYS.values()):
        with wave.open(str(GREETINGS_DIR / f"{key}.wav")) as w:
            assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 24000), key
            assert 1.0 <= w.getnframes() / 24000 <= 3.0, key
        assert f"`{key}`" in prov, key


def test_scripted_greeting_messages_stream_ahead_and_end_the_turn():
    import base64

    from tau2.opening import GREETINGS_DIR, ScriptedGreeting

    g = ScriptedGreeting(AGENT_GREETING, GREETINGS_DIR / "gpt_live_marin.wav", chunk_s=0.1, lead_s=0.4)
    audio = b"".join(base64.b64decode(m["serverContent"]["modelTurn"]["parts"][0]["inlineData"]["data"])
                     for _, m in g.messages if "modelTurn" in m["serverContent"])
    assert audio == g.pcm  # every sample, in order
    first = g.messages[0][1]["serverContent"]
    assert first["outputTranscription"] == {"text": AGENT_GREETING}
    assert [m["serverContent"] for _, m in g.messages[-2:]] == [{"generationComplete": True}, {"turnComplete": True}]
    assert sum(1 for o, _ in g.messages if o == 0.0) == 5 + 0  # 0.4 s lead: the first five 100 ms pieces at once
    assert g.messages[-1][0] <= g.duration_s - 0.4 + 0.1
    a = g.due(0.0)
    assert len(a) == 5 and g.due(0.0) == [] and not g.done
    rest = g.due(10.0)
    assert g.done and len(a) + len(rest) == len(g.messages)
    row = g.row(0.0)
    assert row["source"] == "scripted" and row["matched"] and row["recording"] == "gpt_live_marin"


def test_play_scripted_greeting_on_an_asyncio_clock():
    from tau2.opening import GREETINGS_DIR, ScriptedGreeting, play_scripted_greeting

    t = [100.0]
    got = []

    async def sleep(s):
        t[0] += s

    g = ScriptedGreeting(AGENT_GREETING, GREETINGS_DIR / "gemini_live_kore.wav")
    t0 = asyncio.run(play_scripted_greeting(g, lambda tt, m: got.append((round(tt - 100.0, 3), m)), lambda: t[0], sleep))
    assert t0 == 100.0 and g.done and len(got) == len(g.messages)
    assert got[0][0] == 0.0 and "turnComplete" in got[-1][1]["serverContent"]
    assert got[-1][0] == pytest.approx(g.messages[-1][0], abs=1e-6)


def test_setup_fields_scripted_for_a_recorded_agent_else_prompted():
    from tau2.opening import GREETINGS_DIR

    def cfg(model):
        return SimpleNamespace(calc=SimpleNamespace(live=SimpleNamespace(model=model)))

    class _C(SimpleNamespace):
        def section(self, name):
            return {"generationConfig": {"speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}}}}

    call = _C(world=SimpleNamespace(config={}))
    f = _opening_fields(call, cfg("gemini-3.8-live"))
    assert f == {"kickoff_text": None, "greeting_expected": AGENT_GREETING, "greeting_mode": "scripted",
                 "greeting_wav": str(GREETINGS_DIR / "gemini_live_kore.wav")}
    assert _opening_fields(call, cfg("gander")) == {"kickoff_text": KICKOFF_TEXT, "greeting_expected": AGENT_GREETING}
    prompted = _C(world=SimpleNamespace(config={"agent_opening": {"mode": "prompted"}}))
    assert _opening_fields(prompted, cfg("gemini-3.8-live"))["kickoff_text"] == KICKOFF_TEXT
