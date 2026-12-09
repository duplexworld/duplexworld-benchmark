"""In-car's listening driver (src/cardrive/duplex_user.py): config, the listener's hooks and an offline voice drive. Offline,
nothing billed. Part 1 drives ``DuplexDriver`` with a fake drive, session and voice (seconds). Part 2 runs the real offline voice
drive (the fake Live wire, a scripted driver, the real page) and checks the record (slow, like ``test_voice_drive.py``)."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import duplex_user as du  # noqa: E402
from californiaworld.cardrive.live_wire import AgentEvent  # noqa: E402


# ---------------------------------------------------------------- config and the switch
def test_world_config_is_valid_with_cut_in_and_no_deadline():
    d = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())["duplex"]
    cfg = du.DuplexConfig.from_dict(d)
    assert cfg.enabled and cfg.backchannel and cfg.cut_in and cfg.yield_on_overlap and cfg.filler
    assert du.ListenSettings.from_dict(cfg.listening).cutin_deadline_s == float('inf')
    with pytest.raises(ValueError):
        du.DuplexConfig.from_dict({"nonsense_key": True})
    with pytest.raises(ValueError):
        du.DuplexConfig.from_dict({"nonsense": 1})


def test_the_listener_is_on_by_default_and_the_section_can_turn_it_off():
    d = yaml.safe_load((ROOT / "config" / "world.yaml").read_text())["duplex"]
    b = du.build_duplex_driver(d, fake=True)
    assert b.ears_kind() == "stub" and b.aux_kind() == "stub"
    assert du.build_duplex_driver({"enabled": False}, fake=True) is None
    assert du.build_duplex_driver(d, fake=False).ears_kind() == "vap"


def test_voice_drive_builds_the_listener_from_the_config():
    src = (ROOT / "src" / "cardrive" / "voice.py").read_text()
    assert "build_duplex_driver" in src and "duplex=duplex" in src


# ---------------------------------------------------------------- the listener's hooks, on a fake drive
class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.t += s
        await asyncio.sleep(0.001)   # real time, so the auxiliary worker thread keeps up with the fake clock


class FakeSession:
    def __init__(self, clock: "FakeClock") -> None:
        self.q: list = []
        self.clock = clock

    async def next_event(self, timeout_s: float):   # an event is delivered once the clock has reached its time
        due = [e for e in self.q if e.t <= self.clock.now()]
        if not due:
            return None
        self.q.remove(due[0])
        return due[0]


class FakeVoice:
    def __init__(self, clock: FakeClock) -> None:
        self.clock, self.said, self.speaking = clock, [], False

    async def say(self, text, before_audio=None, on_start=None, pcm=None, kind=None):
        t0 = self.clock.now()
        if on_start:
            on_start({"t": t0})
        self.speaking = True
        await self.clock.sleep(0.5)
        self.speaking = False
        self.said.append((kind or "line", text, t0))
        return self.clock.now()


def _fake_drive(tmp_path):
    clock = FakeClock()
    d = SimpleNamespace(out=tmp_path, clock=clock, now=clock.now, stop=asyncio.Event(), session=FakeSession(clock),
                        voice=FakeVoice(clock), driver=SimpleNamespace(messages=[{"role": "system", "content": "You are a driver."}]),
                        greeting=SimpleNamespace(kickoff_t=None, done=True), user_deciding=False, events=[])
    d._event = lambda t, kind, **kw: d.events.append((kind, kw))
    return d


def _audio(t, secs):
    return AgentEvent(t, "audio", {"bytes": int(secs * 48000), "start": t})


def _feed_agent_turn(d, t0, words):
    """The assistant speaks 8 s: audio in 1 s pieces and a transcript sentence per 2 s."""
    for i in range(8):
        d.session.q.append(_audio(t0 + i, 1.0))
    for i, w in enumerate(words):
        d.session.q.append(AgentEvent(t0 + 2 * i, "transcript", {"text": w}))


async def _run(d, dd, secs):
    task = asyncio.create_task(dd.listen_task())

    async def pump():  # the drive's own reader: reads every event through the tapped next_event
        while not d.stop.is_set():
            await d.session.next_event(0.0)
            await d.clock.sleep(0.05)

    pt = asyncio.create_task(pump())
    while d.clock.now() < secs:
        await asyncio.sleep(0)
        await asyncio.sleep(0.001)
    d.stop.set()
    await asyncio.gather(task, pt, return_exceptions=True)


def _build(tmp_path, aux=None, **over):
    cfg = du.DuplexConfig.from_dict({"ears": "stub", "aux": "stub", **over})
    dd = du.DuplexDriver(cfg, fake=True, aux=aux)
    d = _fake_drive(tmp_path)
    dd.attach(d)
    return d, dd


def _words():
    return ["First I will search for the place you named. ", "Then I will set it as your destination. ",
            "After that I will read you the route. ", "Which one would you like?"]


def test_backchannels_only_after_the_first_line_and_the_setup_is_logged(tmp_path):
    async def go():
        d, dd = _build(tmp_path)
        # before his first line: no sound, whatever the assistant says
        _feed_agent_turn(d, 0.0, _words())
        await _run(d, dd, 9.0)
        assert not [s for s in d.voice.said if s[0] == "backchannel"]
        # after a line of his: the same kind of turn gets backchannels
        (tmp_path / "b").mkdir()
        d2, dd2 = _build(tmp_path / "b")
        await d2.voice.say("Take me to the office, please.", kind="line")
        assert dd2.lines_said == 1
        d2.stop = asyncio.Event()
        _feed_agent_turn(d2, d2.clock.now() + 0.1, _words())
        await _run(d2, dd2, d2.clock.now() + 10.0)
        return d, dd, d2, dd2

    d, dd, d2, dd2 = asyncio.run(go())
    bcs = [s for s in d2.voice.said if s[0] == "backchannel"]
    assert bcs and all(s[1] in ("mm-hm", "okay", "oh, okay", "great", "really?") or s[1] for s in bcs)
    assert dd2.counts["backchannels"] == len(bcs)
    log = [json.loads(l) for l in (tmp_path / "b" / "duplex.jsonl").read_text().splitlines()]
    setup = [r for r in log if r["event"] == "setup"][0]
    assert setup["ears"] == "stub" and setup["cut_in"] is True
    assert any(k == "user_backchannel" for k, _ in d2.events)
    assert dd2.summary()["backchannels"] == len(bcs)


def test_the_greeting_turn_is_muted(tmp_path):
    async def go():
        d, dd = _build(tmp_path)
        d.greeting = SimpleNamespace(kickoff_t=0.0, done=False)   # the agent opening is playing
        await d.voice.say("x", kind="line")
        dd.lines_said = 1
        d.stop = asyncio.Event()
        _feed_agent_turn(d, d.clock.now() + 0.1, ["Hi! How can I help you today? ", "I am ready when you are. "])
        await _run(d, dd, d.clock.now() + 9.0)
        return d, dd

    d, dd = asyncio.run(go())
    assert not [s for s in d.voice.said if s[0] == "backchannel"]
    assert dd.listener.counts["sentences_muted"] >= 1


def test_a_backchannel_that_interrupts_the_assistant_holds_his_next_line(tmp_path):
    async def go():
        d, dd = _build(tmp_path)
        dd._bc_last = {"t0": 5.0, "t1": 5.5}
        d.session.q.append(AgentEvent(5.6, "interrupted"))
        d.clock.t = 5.6
        await d.session.next_event(0.0)
        return d, dd

    d, dd = asyncio.run(go())
    assert dd.counts["agent_interrupted_by_backchannel"] == 1
    assert dd.holds(6.0) and not dd.holds(5.5 + 1.0 + dd.cfg.bc_hold_s + 0.1)


# ---------------------------------------------------------------- the real offline voice drive
def _page_dir() -> Path:
    import os
    cfg = yaml.safe_load((ROOT / "config/world.yaml").read_text())
    return (ROOT / (os.environ.get("CALIFORNIAWORLD_CITY3D_PAGE") or cfg["paths"]["city3d_page"])).resolve()


needs_city = pytest.mark.skipif(not (_page_dir() / "data/route/graph.bin").is_file(), reason="the map is not built here")


def _drive(monkeypatch, tmp_path, name):
    from californiaworld.cardrive import policies as P
    from californiaworld.runtime.run import run

    monkeypatch.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", "models/gemini-3.8-live")
    monkeypatch.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp_path / "exp"))
    monkeypatch.setenv("CALIFORNIAWORLD_CALL_SPEED", os.environ.get("DUPLEX_TEST_SPEED", "6.0"))   # a loaded machine stalls the 6x offline clock: lower it
    monkeypatch.setenv("CALIFORNIAWORLD_RENDER", "soft")   # no GPU: other calls are using it
    monkeypatch.setenv("DWO_NL_JUDGE", "off")
    long_say = ["Sure, I can take you to the Financial District and I have two routes ready for you. The shortest is about a mile. Which would you like?",
                "Okay, the shortest route it is. Start driving north west and at the next junction turn right onto Mission Street. Keep going after that.",
                "Keep going straight for now and I will tell you when the next turn comes up. It is a few blocks away.",
                "At the next junction, turn right and then keep going straight.", "Keep going straight.", "You have arrived, you can park here."]
    drv = P.ScriptedDriver("Jackson Street and Sansome Street", mph=25, first="Hi, can you take me to Jackson Street and Sansome Street please?",
                           asks=[{"turn": 3, "say": "The shortest one, please.", "wants": "pick", "route": "shortest", "match": r"\b(shortest|fastest)\b"}])
    return run(ROOT, "soma-fidi", {"audio_visual": False}, name=name, live=False, log=lambda *_: None, max_turns=14,
               brains={"driver": drv, "guide_lines": long_say})


@needs_city
def test_offline_voice_drive_records_the_listener_and_keeps_the_drive_intact(monkeypatch, tmp_path):
    r = _drive(monkeypatch, tmp_path, "listen")
    rec = Path(r["out"])
    assert (rec / "duplex.jsonl").is_file()
    out = json.loads((rec / "outcome.json").read_text())
    assert out["duplex"]["enabled"] is True
    # the drive itself is as before: lines in record.jsonl are the driver's own lines only (no backchannel in it)
    lines = [json.loads(ln) for ln in (rec / "record.jsonl").read_text().splitlines() if ln.strip()]
    said = " ".join((ln["driver"]["said"] or "") for ln in lines).lower()
    assert "mm-hm" not in said and "uh-huh" not in said
    vt = json.loads((rec / "audio" / "voice_track.json").read_text())
    bc = [u for u in vt["user_lines"] if u.get("kind") == "backchannel"]
    assert len(bc) == out["duplex"]["backchannels"]
    lc = out["duplex"]["listener"]
    if lc["sentences"] >= 1 and out.get("ended") != "stalled":   # a heard sentence gets the stub ears and stub LLM's agreement
        assert out["duplex"]["backchannels"] + out["duplex"]["backchannels_dropped"] >= 1


def test_cut_in_flag_ends_the_wait_and_puts_wait_hang_on_before_his_line(tmp_path):
    """a wrong sentence flagged by the auxiliary LLM, with room from the ears, makes a pending cut-in; cut_due
    says his turn is now while the assistant talks; cut_line prefixes his line once and clears the flag."""
    async def go():
        d, dd = _build(tmp_path, aux=du.StubAux(wrong="Then I will set it"), cut_in=True)
        await d.voice.say("Take me to the office, please.", kind="line")
        d.stop = asyncio.Event()
        _feed_agent_turn(d, d.clock.now() + 0.1, _words())
        seen = {}
        orig = dd.cut_due

        def spy(now):
            r = orig(now)
            seen["due"] = seen.get("due") or r
            return r

        dd.cut_due = spy
        task = asyncio.create_task(dd.listen_task())
        end = d.clock.now() + 10.0
        while d.clock.now() < end:
            await asyncio.sleep(0)
            await d.session.next_event(0.0)
            await d.clock.sleep(0.05)
            if dd.cut_pending is not None:
                seen["line"] = dd.cut_line("I asked for the office.", d.clock.now()) if dd.cut_due(d.clock.now()) else None
                break
        d.stop.set()
        await asyncio.gather(task, return_exceptions=True)
        return d, dd, seen

    d, dd, seen = asyncio.run(go())
    assert dd.counts["cut_ins"] == 1
    assert seen.get("line", "").startswith("Wait, hang on. I asked")
    assert dd.cut_pending is None
    assert any(k == "user_cut_in_flagged" for k, _ in d.events)
    log = [json.loads(l) for l in (tmp_path / "duplex.jsonl").read_text().splitlines()]
    assert any(r["event"] == "cut_in" and r["by"] == "vap" for r in log)


def test_in_progress_turn_complete_is_busy_not_quiet():
    """Gemini 4 Live: turnComplete with interactionStatus IN_PROGRESS is the agent BUSY (the tool call follows its lead-in), only
    IDLE ends its turn; the driver's quiet timer reads 0 while busy, so he neither answers nor ends the call before the tool is called."""
    from californiaworld.cardrive.live_wire import AgentSession
    from californiaworld.cardrive.voice import VoiceDrive

    clock = FakeClock()
    s = AgentSession(api_key="x", setup_msg={"setup": {"model": "models/gemini-4-live"}}, clock=clock, media_resolution=None,
                     wire_factory=lambda *a: SimpleNamespace())
    s._on_message(1.0, {"serverContent": {"turnComplete": True, "interactionStatus": "IN_PROGRESS"}})
    kinds = []
    while not s.queue.empty():
        kinds.append(s.queue.get_nowait().kind)
    assert kinds == ["busy"] and s.busy(2.0) and not s.busy(1.0 + AgentSession.IN_PROGRESS_MAX_S + 1)
    d = object.__new__(VoiceDrive)
    d.session, d.agent_last_t = s, 0.5
    d.now = lambda: 3.0
    assert VoiceDrive._agent_quiet_for(d) == 0.0           # busy: not quiet
    s._on_message(4.0, {"serverContent": {"turnComplete": True, "interactionStatus": "IDLE"}})
    kinds = []
    while not s.queue.empty():
        kinds.append(s.queue.get_nowait().kind)
    assert kinds == ["turn_complete"] and not s.busy(4.1)   # IDLE ends the turn
    s2 = AgentSession(api_key="x", setup_msg={"setup": {"model": "models/gemini-3.8-live"}}, clock=clock, media_resolution=None, wire_factory=lambda *a: SimpleNamespace())
    s2._on_message(1.0, {"serverContent": {"turnComplete": True}})
    assert s2.queue.get_nowait().kind == "turn_complete" and not s2.busy(1.1)   # 3.8: every turnComplete is idle
