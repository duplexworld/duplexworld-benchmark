# HomeWorld's full-duplex user (src/runtime/duplex_user.py, tau2.user.listening): offline calls and unit checks, nothing billed
"""Offline calls (fake world, the stage oracle, the stub ears and the stub auxiliary LLM; no network) with full duplex on
(the default) and off, plus unit checks of the yield rule and of reactions that come too late.

- A backchannel is spoken while the assistant talks, logged (duplex.jsonl, events, the voice track's kind), and is no
 line: not in the transcript, no request, no reply settled.
- A cut-in (the stub flags a sentence as wrong) is spoken over the assistant and stops its turn (the fake wire's
 ``interrupted``), logged as a user line of kind interruption.
- No reaction to the agent's greeting; a reaction that comes after the assistant went quiet is dropped; the user stops
 when talked over (1 s, 5 s when she cut in); duplex off is the half-duplex call as before.
"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from hw_kit import WORLD, settings

from homeworld.runtime.duplex_user import DuplexConfig, DuplexUser, PcmTap, build_duplex_user
from homeworld.runtime.run import build_call

TASK = "home_e03_first_light"
LONG = ("I will turn on the kitchen lamp for you right now. It is the small lamp on the counter by the window, next to "
        "the kettle and the bread box. I am checking that it has power and that its switch works. Then I will look at the "
        "plug and the cable as well, so that nothing is left loose on the floor tonight.")


def _rows(path):
    p = Path(path)
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.is_file() else []


def _run(tmp_path, name, **kw):
    ep, w, raw = build_call(WORLD, TASK, settings("video_zoom"), speed=8.0, world_kind="fake", out=str(tmp_path / name / "record"),
                            name=name, overwrite=True, **kw)
    try:
        out = asyncio.run(ep.run())
    finally:
        w.stop()
        raw.close()
    return out, ep.rec.root, ep


@pytest.fixture(scope="module")
def on_call(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("duplex_on"), "dx_on")


@pytest.fixture(scope="module")
def cut_call(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("duplex_cut"), "dx_cut", close_at_s=60.0, duplex={"stub_wrong": r"kitchen lamp"},
                fake_opts={"replies": [[".", [{"say": LONG}]]]})


def test_world_setting_is_on_by_default():
    d = WORLD.config["duplex"]
    assert d["enabled"] is True and d["backchannel"] is True and d["cut_in"] is True and d["ears"] == "auto"
    cfg = DuplexConfig.from_dict(d)
    assert cfg.aux_llm["model"] == "azure/responses/gpt-6-luna" and cfg.aux_llm["reasoning_effort"] == "none"
    du = build_duplex_user(WORLD.config, None, fake=True)
    assert du.ears_kind() == "stub" and du.aux_kind() == "stub"
    assert build_duplex_user(WORLD.config, None, fake=False).ears_kind() == "vap"
    assert build_duplex_user(WORLD.config, {"enabled": False}, fake=True) is None
    with pytest.raises(ValueError):
        DuplexConfig.from_dict({"nope": 1})


def test_backchannel_spoken_during_the_assistant_turn_and_logged(on_call):
    out, root, ep = on_call
    assert out["ended_by"] == "user_end"
    dx = _rows(root / "duplex.jsonl")
    bcs = [r for r in dx if r["event"] == "backchannel_spoken"]
    assert bcs, "the offline oracle call has at least one backchannel"
    assert all(r["words"] in ("mm-hm", "okay") for r in bcs)
    agent = [r for r in _rows(root / "transcript.jsonl") if r["speaker"] == "assistant"]
    for b in bcs:  # while an assistant turn was being heard
        assert any(a["t0"] - 1e-3 <= b["t0"] <= a["t1"] + 1e-3 for a in agent), b
    ev = _rows(root / "events.jsonl")
    assert sum(e["kind"] == "user_backchannel" for e in ev) == len(bcs)
    assert sum(r.get("kind") == "backchannel" for r in ep.session.track.user) == len(bcs)
    # a backchannel is no line: not in the transcript, no request, the three requests once each in order
    assert not [r for r in _rows(root / "transcript.jsonl") if r["speaker"] == "user" and r["text"] in ("mm-hm", "okay")]
    assert [e["stage"] for e in ev if e["kind"] == "request"] == ["ST1", "ST2", "ST3"]
    s = next(e for e in ev if e["kind"] == "duplex_summary")
    assert s["backchannels"] == len(bcs) and s["ears"] == "stub" and s["aux"] == "stub" and s["listener"]["aux_usd"] == 0.0
    st = json.loads((root / "stages.json").read_text())
    assert st["n_stages_passed"] == 3


def test_no_reaction_to_the_greeting(on_call):
    out, root, ep = on_call
    dx = _rows(root / "duplex.jsonl")
    assert any(r["event"] == "greeting_turn_muted" and r["turn"] == 1 for r in dx)
    assert any(r["event"] == "sentence_muted" and r["turn"] == 1 for r in dx)
    assert not any(r["event"] == "aux" and r.get("turn") == 1 for r in dx)
    first_user = min(r["t0"] for r in _rows(root / "transcript.jsonl") if r["speaker"] == "user")
    assert all(r["t0"] > first_user for r in dx if r["event"] == "backchannel_spoken")


def test_interruption_cuts_the_assistant_turn_and_is_logged(cut_call):
    out, root, ep = cut_call
    dx = _rows(root / "duplex.jsonl")
    cuts = [r for r in dx if r["event"] == "cut_in_spoken"]
    assert len(cuts) >= 1 and cuts[0]["why"] and cuts[0]["text"] == "Wait, that's not right."
    lines = [r for r in _rows(root / "transcript.jsonl") if r["speaker"] == "user" and r.get("kind") == "interruption"]
    assert lines and lines[0]["text"] == "Wait, that's not right."
    gen = [r for r in _rows(root / "transcript.jsonl") if r["speaker"] == "assistant" and r.get("interrupted")]
    assert gen and gen[0]["t0"] < lines[0]["t0"] <= gen[0]["t1"] + 1e-3  # the assistant's turn she cut into was stopped
    assert ep.session.wire.barge_ins and any(r["event"] == "agent_interrupted" and r["by"] == "cut_in" for r in dx)
    assert any(e["kind"] == "user_cut_in" for e in _rows(root / "events.jsonl"))
    assert any(r.get("kind") == "interruption" for r in ep.session.track.user)


class _Voice:
    def __init__(self):
        self.speaking = False
        self.cuts = []
        self.said = []

    async def say(self, text, before_audio=None, on_start=None, pcm=None, kind=None):
        self.said.append((text, kind))
        if on_start:
            on_start({"t": 0.0})
        return 0.5

    def cut(self):
        self.cuts.append(1)
        self.speaking = False
        return 9.0


def _unit(tmp_path, **cfg):
    async def next_event(timeout=0.5):
        return None

    tmp_path.mkdir(parents=True, exist_ok=True)
    events = []
    t = {"now": 0.0}
    ep = SimpleNamespace(rec=SimpleNamespace(root=tmp_path), user_sim=SimpleNamespace(), session=SimpleNamespace(next_event=next_event),
                         voice=_Voice(), now=lambda: t["now"], ev=lambda kind, **kw: events.append((kind, kw)), greeting=None,
                         user_speaking=False, stop_event=asyncio.Event(), transcript=[], user_turns=1, closing_t=None, user_busy=False)
    du = DuplexUser(DuplexConfig.from_dict(cfg), fake=True)
    du.attach(ep)
    return du, ep, t, events


def test_yield_when_talked_over(tmp_path):
    du, ep, t, events = _unit(tmp_path)
    du.listener.agent_audio(1.0, 10.0)  # the assistant talks from 1 s to 11 s
    du._line = {"t0": 0.5, "kind": "line", "over_agent": False}  # her line started while it was quiet
    ep.voice.speaking = True
    for now in (1.0, 1.5, 1.9):
        du._yield_check(now)
    assert not ep.voice.cuts
    du._yield_check(2.0)
    assert ep.voice.cuts and du.counts["yields"] == 1 and events[-1][0] == "user_yielded"
    assert events[-1][1]["threshold_s"] == 1.0
    du2, ep2, t2, _ = _unit(tmp_path / "b")
    du2.listener.agent_audio(1.0, 10.0)
    du2._line = {"t0": 1.2, "kind": "interruption", "over_agent": True}  # she cut in: 5 s
    ep2.voice.speaking = True
    for now in (1.2, 3.0, 6.0):
        du2._yield_check(now)
    assert not ep2.voice.cuts
    du2._yield_check(6.3)
    assert ep2.voice.cuts
    du.finish()
    du2.finish()
    assert any(json.loads(x)["event"] == "yield" for x in (tmp_path / "duplex.jsonl").read_text().splitlines())


def test_a_reaction_after_the_assistant_went_quiet_is_dropped(tmp_path):
    du, ep, t, events = _unit(tmp_path)
    du.listener.agent_audio(0.0, 2.0)
    t["now"] = 3.0  # the assistant is quiet by now
    asyncio.run(du._backchannel({"do": "backchannel", "n": 1, "words": "mm-hm", "spoken": "mm-hm", "kind": "agreement", "t_fire": 1.9}))
    assert du.counts["backchannels_dropped"] == 1 and not ep.voice.said
    ep.user_sim.cut_in_line = lambda view, heard: {"text": "Wait, that's not right.", "kind": "interruption"}
    ep.user_view = lambda now, frame: {"t": now, "transcript": []}
    ep.latest_frame_path = None
    ep.user_say = None  # never reached
    asyncio.run(du._cut_in({"do": "cut_in", "n": 1, "why": "x", "by": "vap"}))
    assert du.counts["cut_ins_dropped"] == 1
    du.finish()
    dx = _rows(tmp_path / "duplex.jsonl")
    assert any(r["event"] == "backchannel_dropped" and r["reason"] == "the assistant went quiet first" for r in dx)
    assert any(r["event"] == "cut_in_dropped" and r["reason"] == "the assistant's turn ended first" for r in dx)


def test_duplex_off_is_the_half_duplex_call(tmp_path):
    out, root, ep = _run(tmp_path, "dx_off", duplex={"enabled": False})
    assert ep.duplex is None and not (root / "duplex.jsonl").exists()
    assert ep.session.wire.barge_in is False and not ep.session.wire.barge_ins
    assert not any(r.get("kind") in ("backchannel", "interruption") for r in ep.session.track.user)
    assert "say" not in vars(ep.voice)  # the voice is the plain SpokenUser, no microphone lock
    ev = _rows(root / "events.jsonl")
    assert [e["stage"] for e in ev if e["kind"] == "request"] == ["ST1", "ST2", "ST3"] and out["ended_by"] == "user_end"
    assert not any(e["kind"].startswith("user_backchannel") or e["kind"] == "duplex_summary" for e in ev)


def test_pcm_tap_aligns_both_streams(tmp_path):
    tap = PcmTap(tmp_path, t0=10.0)
    tap.agent(11.0, b"\x01\x00" * 24000)  # 1 s of agent audio at call time 1 s
    tap.cut(11.5)
    tap.user(10.5, b"\x02\x00" * 1600)  # 0.1 s of mic at call time 0.5 s
    tap.close()
    a = (tmp_path / "audio" / "agent_played_24k.pcm").read_bytes()
    u = (tmp_path / "audio" / "user_16k.pcm").read_bytes()
    assert len(a) == int(1.5 * 24000) * 2 and a[:2] == b"\x00\x00" and a[-2:] == b"\x01\x00"
    assert len(u) == int(0.6 * 16000) * 2 and u[-2:] == b"\x02\x00"
