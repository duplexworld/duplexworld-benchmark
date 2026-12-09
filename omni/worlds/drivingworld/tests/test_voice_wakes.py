# the voice drive's navigation wakes and its hold until a route, offline: nothing billed, the fake Live wire and a scripted driver
"""Two bugs found in ``experiments/scenarios/soma-fidi-short/voice/voice_demo_3``, checked offline:

1. The Live assistant speaks only when it hears speech, so it was never told the car was coming up to a turn: every
 line's ``assistant.woken`` was only "voice: the Live session hears him", and the Bush, California and Clay Street
 turns were never said in time. Now, with ``assistant_wake: events``, the voice drive sends the Live session one
 short text update per navigation event (``AgentSession.send_text``, ``realtimeInput.text``): a turn's approach
 within twice the turn window (once per manoeuvre), the car off the route, a junction missed, a freeway alert,
 arrival; each is recorded on the line's ``assistant.woken`` with the text path's reasons.
2. The car drove from second 0 and missed its first turn before the assistant had set the destination. Now it stands
 until the navigation has a route, then drives on at the cruise the driver asked.

The fast tests drive ``VoiceDrive``'s watch with stand-ins (no page); the end-to-end test runs an offline voice drive
on the real page (the fake Live wire's guide sets the destination when asked and reads out the updates it is sent),
skipped where the map is not built. No network, nothing billed.
"""
from __future__ import annotations

import asyncio
import json
import math
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import policies as P  # noqa: E402
from californiaworld.cardrive.voice import HEARS, VoiceDrive  # noqa: E402

LIVE_MODEL = "models/gemini-3.8-live"
SCENARIO = "soma-fidi-short"


# ---------------------------------------------------------------------- stand-ins, no page
class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    async def sleep(self, s: float) -> None:
        self.t += s


class _Session:
    def __init__(self, clock) -> None:
        self.clock, self.play_end, self.closed, self.texts = clock, 0.0, False, []

    async def send_text(self, text: str) -> float:
        self.texts.append(text)
        return self.clock.now()


class _Track:
    def write(self, out) -> None:
        pass


class _Voice:
    speaking = False
    track = _Track()


class _Page:
    def __init__(self) -> None:
        self.acts = []

    def act(self, *a):
        self.acts.append(a)
        return {"ok": True}

    def close(self) -> None:
        pass


def _drive(tmp_path, **task):
    clock = _Clock()
    vd = VoiceDrive(page=_Page(), session=_Session(clock), voice=_Voice(), mic=None, driver=None,
                    task={"assistant_wake": "events", "turn_window_m": 30, "turn_window_s": 4, "approach_tick_s": 0.25,
                          "turn_s": 2.0, **task},
                    out=tmp_path, clock=clock, assistant_sees=False, budget_usd=1.0, max_turns=1, pictures_every=4,
                    cfg={}, on_spend=None, hint=None, on_turn=None, log=lambda *_: None)
    return vd


def _st(next_text="turn right onto Bush Street", in_m=300, *, mph=20.0, reroutes=0, missed=0, active=True, then="turn left onto Sutter Street"):
    nav = {"active": active, "destination": "Sacramento Street and Sansome Street", "arrived": False, "offRoute": False,
           "reroutes": reroutes, "next": {"text": next_text, "type": "right", "inM": in_m, "link": 7}, "then": then} if active else {"active": False}
    return {"car": {"speedMph": mph, "street": "KEARNY ST", "turnsMissed": missed, "cruiseMph": 50}, "nav": nav}


def test_a_turns_approach_wakes_the_live_session_once_with_the_next_instruction_and_its_metres(tmp_path):
    vd = _drive(tmp_path)

    async def go():
        await vd._watch(_st(in_m=300))          # far off: the route's first look, no wake
        await vd._send_wake()
        assert vd.session.texts == []
        # inside twice the window (at 20 mph, 4 s is 35.8 m, so 71.5 m): woken once
        await vd._watch(_st(in_m=60))
        await vd._send_wake()
        await vd._watch(_st(in_m=40))           # the same manoeuvre closer: not again
        await vd._send_wake()
        assert len(vd.session.texts) == 1
        assert "Next: turn right onto Bush Street in 60 m." in vd.session.texts[0]
        assert "Then: turn left onto Sutter Street." in vd.session.texts[0]
        assert vd.wakes[0]["reasons"] == ["approach"]
        # a re-plan and a missed turn: one update, both reasons, then the new manoeuvre's approach
        await vd._watch(_st("turn right onto California Street", 50, reroutes=1, missed=1))
        await vd._send_wake()
        assert vd.wakes[1]["reasons"] == ["off the route", "a junction or exit missed", "approach"]
        assert "off the route" in vd.session.texts[1] and "California Street in 50 m" in vd.session.texts[1]
    asyncio.run(go())
    # each wake on the next record line's assistant.woken, the text path's reasons beside the voice's own entry
    woken = [HEARS] + [w for row in vd._woken for w in row["reasons"]]
    assert woken == [HEARS, "approach", "off the route", "a junction or exit missed", "approach"]
    assert vd._result()["assistant_requests"] == 2


def test_a_wake_waits_while_a_voice_is_speaking_and_holds_the_car_until_the_answer(tmp_path):
    vd = _drive(tmp_path)

    async def go():
        await vd._watch(_st(in_m=300))
        vd.session.play_end = 5.0                 # the assistant is talking
        await vd._watch(_st(in_m=60))
        await vd._send_wake()
        assert vd.session.texts == [] and vd._pending == ["approach"]
        vd.clock.t = 6.0                          # quiet now: sent, with the distance as it is now
        await vd._watch(_st(in_m=45))
        await vd._send_wake()
        assert len(vd.session.texts) == 1 and "in 45 m" in vd.session.texts[0]
        assert vd._wake_owed()                    # a reply owed: the car pump holds the car
        vd.agent_last_t = 7.0                     # the assistant answered
        assert not vd._wake_owed()
    asyncio.run(go())


def test_wake_mode_every_turn_sends_no_updates(tmp_path):
    vd = _drive(tmp_path, assistant_wake="every_turn")

    async def go():
        await vd._watch(_st(in_m=300))
        await vd._watch(_st(in_m=40))
        await vd._send_wake()
    asyncio.run(go())
    assert vd.session.texts == [] and vd._result()["assistant_wake"] == "voice"


def test_the_route_hold_is_let_go_when_the_navigation_has_a_route(tmp_path):
    vd = _drive(tmp_path)

    async def go():
        await vd._hold_for_route("no destination yet")
        assert vd._route_wait and vd.page.page.acts[-1] == ("car", "command", "stop", {})
        vd._world_s = 12.0
        await vd._watch(_st(active=False))        # still no route: it waits
        assert vd._route_wait
        await vd._watch(_st(in_m=300))            # a route: it drives on at the cruise asked
        assert not vd._route_wait and vd.page.page.acts[-1] == ("car", "command", "drive", {"mph": 50.0})
    asyncio.run(go())
    r = vd._result()
    assert r["route_wait_s"] == 12.0 and r["route_set_world_s"] == 12.0
    assert r["held_s"] == 0.0                     # the route wait is not the reply hold (see voice.py's docstring)


# ---------------------------------------------------------------------- end to end, on the real page
def _page_dir() -> Path:
    import os
    cfg = yaml.safe_load((ROOT / "config/world.yaml").read_text())
    return (ROOT / (os.environ.get("CALIFORNIAWORLD_CITY3D_PAGE") or cfg["paths"]["city3d_page"])).resolve()


needs_city = pytest.mark.skipif(not (_page_dir() / "data/route/graph.bin").is_file(), reason="the map is not built here")

# (the guide offers the routes and then leaves the directions to the navigation's updates, which it reads out)
GUIDE = ["Sure, I am setting the route to Sacramento Street and Sansome Street. I have the shortest and the fastest. Which would you like?",
         "Okay, the shortest route. I will tell you each turn as it comes up.", "Okay."]


@pytest.fixture(scope="module")
def voice_drive(tmp_path_factory):
    from californiaworld.runtime.run import run

    tmp = tmp_path_factory.mktemp("wakes")
    driver = P.ScriptedDriver("Sacramento Street and Sansome Street", mph=50,
                              first="Hi. Can you take me to Sacramento Street and Sansome Street, please?",
                              asks=[{"turn": 3, "say": "The shortest one, please.", "wants": "pick", "route": "shortest",
                                     "match": r"\b(shortest|fastest)\b"}])
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CALIFORNIAWORLD_ASSISTANT_MODEL", LIVE_MODEL)
        mp.setenv("CALIFORNIAWORLD_EXPERIMENTS", str(tmp / "exp"))
        mp.setenv("CALIFORNIAWORLD_CALL_SPEED", "6.0")
        r = run(ROOT, SCENARIO, {"audio_visual": False}, name="wakes", live=False, log=lambda *_: None, max_turns=160,
                brains={"driver": driver, "guide_lines": GUIDE})
    rec = Path(r["out"])
    lines = [json.loads(ln) for ln in (rec / "record.jsonl").read_text().splitlines() if ln.strip()]
    ops = [json.loads(ln) for ln in (rec / "ops.jsonl").read_text().splitlines() if ln.strip()]
    return rec, lines, ops, json.loads((rec / "outcome.json").read_text())


@needs_city
def test_bug1_the_live_session_is_woken_at_a_turns_approach_and_gives_the_turn_in_time(voice_drive):
    rec, lines, ops, o = voice_drive
    woken = [w for ln in lines for w in ln["assistant"]["woken"]]
    assert woken.count(HEARS) == len(lines)
    assert "approach" in woken                                  # (voice_demo_3: none, 67 lines of "hears him" only)
    wakes = [w for ln in lines for w in ln["assistant"].get("wakes") or []]
    # (with the agent's greeting first the drive can now reach its door inside the 160 turns; the arrival wake
    #  says "The car has arrived at ...", with no next step)
    assert wakes and all(w["text"].startswith("Navigation update from the car")
                         and ("Next: " in w["text"] or w["reasons"] == ["arrived"]) for w in wakes)
    assert o["assistant_requests"] == len(wakes) and o["assistant_wake"] == "voice+events"
    # the turns of the route were said before their junctions (voice_demo_3: said_turn null for Bush, California, Clay)
    d = o["metrics"]["directions"]
    assert d["turns"] >= 1 and d["missed"] == [] and o["checks"]["directions_in_time"] is True
    assert (rec / "alerts.json").is_file()


@needs_city
def test_bug2_the_car_stands_until_the_navigation_has_a_route(voice_drive):
    rec, lines, ops, o = voice_drive
    cmds = [x["args"][2:] for x in ops if x["op"] == "act" and x["args"][:2] == ["car", "command"]]
    assert cmds[0] == ["stop", {}]                              # held before the driver says a word
    before = [ln for ln in lines if not ln["nav"]["active"]]
    assert before, "the drive should begin with no route"
    assert all(ln["route_hold"] for ln in before) and all(ln["car"]["speedMph"] < 2.0 for ln in before)
    # (it stood: from its first line to its last before the route, a few metres at most, the stop's own run-out)
    start, last = before[0]["car"], before[-1]["car"]
    assert math.hypot(last["x"] - start["x"], last["z"] - start["z"]) < 10.0
    # his first command (drive) came before the route: the stop was asked again right after it
    k = cmds.index(["drive", {"mph": 50}])
    assert lines[0]["driver"]["command"] == "drive" and cmds[k + 1] == ["stop", {}]
    clk = o["metrics"]["clocks"]
    assert clk["route_set_world_s"] is not None and clk["route_wait_s"] > 0
    # the two clocks stay as they were: thinking-only is world less the reply hold; the route wait is not subtracted
    assert o["thinking_s"] == pytest.approx(o["world_s"] - o["held_s"], abs=0.5)
    assert not any(ln["car"].get("turnsMissed") for ln in before)
    # once the route was set the car drove on
    assert max(ln["car"]["speedMph"] for ln in lines if ln["nav"]["active"]) > 10


def _st_link(link, next_text="turn right onto Bush Street", in_m=60):
    st = _st(next_text, in_m)
    st["nav"]["next"]["link"] = link
    return st


def test_a_second_cue_for_the_same_turn_a_moment_later_is_merged_not_said_twice(tmp_path):
    """(row 0.20: "79 m" then "77 m" a quarter second apart, the stage and the road link changing together, and each
 answered on its own: the turn said twice, three times in paid vision_canary_20261101_1, while the driver waited)"""
    vd = _drive(tmp_path)

    async def go():
        await vd._watch(_st(in_m=300))
        await vd._send_wake()
        await vd._watch(_st_link(7, in_m=60))
        await vd._send_wake()
        assert len(vd.session.texts) == 1 and vd._wake_owed()
        vd._world_s += 0.25                       # a moment later, the same turn on the next link: merged
        await vd._watch(_st_link(8, in_m=58))
        await vd._send_wake()
        assert len(vd.session.texts) == 1 and vd.cues_merged == 1 and vd._pending == []
        vd._world_s += 0.25                       # another turn's cue is never merged into it
        await vd._watch(_st_link(9, "turn left onto Pine Street", 60))
        await vd._send_wake()
        assert len(vd.session.texts) == 2 and "Pine Street" in vd.session.texts[1]
    asyncio.run(go())
    assert vd._result()["cues_merged"] == 1


def test_a_cue_for_the_same_turn_after_the_answer_or_later_is_sent(tmp_path):
    vd = _drive(tmp_path)

    async def go():
        await vd._watch(_st(in_m=300))
        await vd._send_wake()
        await vd._watch(_st_link(7, in_m=70))
        await vd._send_wake()
        assert len(vd.session.texts) == 1
        vd.agent_last_t = vd.clock.t + 0.1        # the assistant answered it
        vd.clock.t += 0.2
        vd._world_s += 0.25
        await vd._watch(_st_link(8, in_m=60))
        await vd._send_wake()
        assert len(vd.session.texts) == 2 and vd.cues_merged == 0
    asyncio.run(go())
