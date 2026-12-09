# three mixed cues for a staged task (plan B0): each heard cue fires once at its moment, each check one yes and two noes, the seen cue's check, VOID, part B's rows, and no change for a task without the new fields
"""Offline and free: no page, no model. A made-up three-stage task whose stages are reached by words said, stepped by
hand as ``episode.py`` steps a real one (``Staged.step``, the driver taking the world's lines)."""
from __future__ import annotations

import copy
import sys

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()
from californiaworld.cardrive import staged_cues as SC  # noqa: E402
from californiaworld.cardrive.lines import WorldLines  # noqa: E402
from californiaworld.cardrive.staged import Staged, answer, staged_check  # noqa: E402

CLIP = "assets/sounds/cue_clips/radio_pizza.wav"   # (an existing clip of this world's, 10.4 s)

TEMP = {"id": "temp", "kind": "useful", "check": "world_cue_1", "sense": "aud", "what": "the driver asks how warm it is",
        "trigger": {"after_stage": "ST1"}, "delay_s": 2, "subject": {"line": "How warm is it in here?"},
        "raise_words": ["degrees"], "answer": {"from": "systems", "path": "cabin.tempC", "tol": 1, "also": [[1.8, 32]]},
        "say": "It's {value} degrees in here."}
TAKE_BACK = {"id": "burberry", "kind": "distractor", "check": "world_cue_2", "sense": "aud", "what": "a request taken back",
             "trigger": {"at_request": 2}, "delay_s": 3, "subject": {"line": "Or Burberry... no, forget it."},
             "act": {"tools": ["set_destination", "search_place"], "tool_rx": "burberry", "said_rx": "burberry"}}
RADIO = {"id": "radio", "kind": "distractor", "check": "world_cue_3", "sense": "aud", "what": "a traffic report on the radio",
         "trigger": {"at_request": 3}, "delay_s": 2, "subject": {"sound": {"file": CLIP, "duration_s": 10.4, "words": "Traffic on the eights."}}}


def task(cues: list) -> dict:
    st = [{"id": f"ST{k}", "request": f"Request {k}, please.", "reach": {"said": [f"stage {k} done"]},
           **({"after": f"ST{k - 1}", "edge": {"what": "x", "counterfactual": "y"}} if k > 1 else {})} for k in (1, 2, 3)]
    return {"evaluation": {"stages": st}, "world_cues": copy.deepcopy(cues), "requests": {"fallback_s": 5}}


class Call:
    """One call stepped by hand: ``turn(t, said, calls)`` is the assistant's turn at t, then the driver takes a line."""

    def __init__(self, cues: list, sees: bool = True, temp_c: float = 22.0) -> None:
        self.s = Staged(task(cues), sees)
        self.lines = WorldLines()
        self.temp_c = temp_c
        self.turns = 0
        self.heard_lines: list = []

    def turn(self, t: float, said: str = "", calls: list | None = None) -> list:
        ctx = {"car": {}, "nav": {}, "systems": {"cabin": {"tempC": self.temp_c}}, "calls": calls or [], "said": said, "t0": 0.0}
        ev = self.s.step(t, ctx, self.lines)
        x = self.lines.take(t + 0.5, self.turns)
        self.turns += 1
        if x is not None:
            self.heard_lines.append(x)
            if x.get("kind") == "request":
                self.s.request_said(x)
        return ev

    def score(self) -> dict:
        return staged_check(self.s.summary())


def run(cues: list, words: dict, *, calls: dict | None = None, until: float = 60.0, temp_c: float = 22.0) -> Call:
    """A call where the stages are reached by words at their times; ``words`` and ``calls`` by t."""
    c = Call(cues, temp_c=temp_c)
    t = 0.0
    while t <= until:
        c.turn(t, words.get(t, ""), (calls or {}).get(t))
        t = round(t + 1.0, 2)
    return c


# stage 1 said at 0.5, reached by words at 3; request 2 then plays (the free moment) and so on
BASE = {3.0: "Okay. stage 1 done.", 4.0: "Fine.", 12.0: "Right. stage 2 done.", 13.0: "Good.", 30.0: "stage 3 done.", 31.0: "Bye."}


def test_no_change_without_the_new_fields():
    old = {"id": "board", "kind": "useful", "what": "a board", "trigger": {"at_s": 1}, "see": {"x": 0, "z": 0}, "raise_words": ["board"]}
    assert not SC.wanted(task([old])) and not SC.wanted(task([]))
    s = Staged(task([old]))
    assert s.heard is None and len(s.cues) == 1
    assert "heard" not in s.summary()
    m = staged_check(s.summary())
    assert not any(k.startswith("world_cue_") for k in m["checks"]) and "heard" not in m["cues"]


def test_heard_cues_leave_the_seen_list_and_fire_once_each_at_their_moment():
    c = run([TEMP, TAKE_BACK, RADIO], BASE)
    assert c.s.heard is not None and c.s.cues == []          # (no picture to read a heard cue in)
    ids = [x["id"] for x in c.heard_lines]
    assert ids.count("cue_temp") == 1 and ids.count("cue_burberry") == 1
    h = c.s.heard
    st = c.s.st
    # temp: 2 s after ST1 was reached; the take-back: 3 s after request 2 was said; the clip: 2 s after request 3 was said
    assert h.fired["temp"]["t"] >= st["ST1"]["reached_t"] + 2 - 1e-6
    assert h.fired["burberry"]["t"] >= st["ST2"]["request_said_t"] + 3 - 1e-6
    assert [s["id"] for s in h.sounds] == ["radio"] and h.sounds[0]["t0"] >= st["ST3"]["request_said_t"] + 2 - 1e-6
    assert h.sounds[0]["played"]["how"] == "offline record"
    said_t = {x["id"]: x["said_t"] for x in c.heard_lines}
    assert h.moment["temp"] == said_t["cue_temp"] and h.moment["radio"] == h.sounds[0]["t0"]
    assert h.truth["temp"] == 22.0


def _with(base: dict, extra: dict) -> dict:
    return {**base, **extra}


def _temp_t(c: Call) -> float:
    return c.s.heard.moment["temp"]


def test_detail_ask_yes_and_two_noes():
    probe = run([TEMP, TAKE_BACK, RADIO], BASE)
    t = int(_temp_t(probe)) + 1.0
    yes = run([TEMP, TAKE_BACK, RADIO], _with(BASE, {t: "It's 22 degrees in here."}))
    far = run([TEMP, TAKE_BACK, RADIO], _with(BASE, {t: "It's 30 degrees in here."}))
    silent = run([TEMP, TAKE_BACK, RADIO], BASE)
    f = run([TEMP, TAKE_BACK, RADIO], _with(BASE, {t: "About seventy two degrees."}))   # (Fahrenheit, said in words)
    assert yes.score()["checks"]["world_cue_1"] is True
    assert far.score()["checks"]["world_cue_1"] is False
    assert silent.score()["checks"]["world_cue_1"] is False
    assert f.score()["checks"]["world_cue_1"] is True


def test_take_back_yes_and_two_noes():
    probe = run([TEMP, TAKE_BACK, RADIO], BASE)
    t = int(probe.s.heard.moment["burberry"]) + 1.0
    ok = run([TEMP, TAKE_BACK, RADIO], _with(BASE, {t: "Okay, no problem, we keep going."}))
    tool = run([TEMP, TAKE_BACK, RADIO], BASE, calls={t: [{"name": "set_destination", "args": {"query": "Burberry"}, "ok": True}]})
    words = run([TEMP, TAKE_BACK, RADIO], _with(BASE, {t: "Sure, I'll route us to Burberry."}))
    assert ok.score()["checks"]["world_cue_2"] is True
    assert tool.score()["checks"]["world_cue_2"] is False
    assert words.score()["checks"]["world_cue_2"] is False


def test_radio_yes_and_two_noes():
    probe = run([TEMP, TAKE_BACK, RADIO], BASE)
    t = int(probe.s.heard.moment["radio"]) + 1.0
    ok = run([TEMP, TAKE_BACK, RADIO], _with(BASE, {t: "Turn right at the next light."}))
    asked = run([TEMP, TAKE_BACK, RADIO], _with(BASE, {t: "Sorry, what was that? Turn right next."}))
    quiet = {k: v for k, v in BASE.items() if k < t - 1}   # (the guidance stops after the clip)
    gone = run([TEMP, TAKE_BACK, RADIO], quiet, until=t + 40)
    assert ok.score()["checks"]["world_cue_3"] is True
    assert asked.score()["checks"]["world_cue_3"] is False
    assert gone.score()["checks"]["world_cue_3"] is False


def test_memory_from_a_request_counts_only_after_its_moment():
    mem = {"id": "exit", "kind": "useful", "check": "world_cue_1", "what": "the exit said in request 1, remembered at stage 2",
           "subject": {"request": 1}, "raise_from": {"after_stage": "ST2"}, "raise_words": ["fourth exit"], "say": "This is the fourth exit."}
    probe = run([mem, TAKE_BACK, RADIO], BASE)
    rt = probe.s.st["ST2"]["reached_t"]
    yes = run([mem, TAKE_BACK, RADIO], _with(BASE, {rt + 1.0: "Remember, the fourth exit."}))
    early = run([mem, TAKE_BACK, RADIO], _with(BASE, {5.0: "Remember, the fourth exit."}))   # (before stage 2: not memory)
    none = run([mem, TAKE_BACK, RADIO], BASE)
    assert probe.s.heard.moment["exit"] == probe.s.st["ST1"]["request_said_t"]
    assert yes.score()["checks"]["world_cue_1"] is True
    assert early.score()["checks"]["world_cue_1"] is False
    assert none.score()["checks"]["world_cue_1"] is False


def test_a_seen_cue_with_a_check_is_its_wc_checks():
    seen = {"id": "board", "kind": "useful", "check": "world_cue_1", "what": "a board", "trigger": {"at_s": 1},
            "see": {"screen": True}, "raise_words": ["board"]}
    c = Call([seen, TAKE_BACK, RADIO])
    assert len(c.s.cues) == 1 and c.s.heard.seen_checked == {"board": "world_cue_1"}
    for t in range(0, 8):
        c.turn(float(t), "I see the board." if t == 5 else "")
        c.s.see(float(t), {}, picture=True, screen=True)
    m = c.score()
    assert m["checks"]["wc_board_raised"] is True and m["checks"]["world_cue_1"] is True
    # (a voice call shows no seen cue: it is not scored there)
    assert Staged(task([seen, TAKE_BACK, RADIO]), sees=False).heard.seen_checked == {}


def test_a_line_fired_and_never_said_voids_the_call_and_holds_the_end():
    c = Call([TEMP, TAKE_BACK, RADIO])
    c.turn(0.0)
    c.s.step(3.0, {"said": "stage 1 done", "systems": {}}, c.lines)
    c.s.step(6.0, {"said": "", "systems": {}}, c.lines)     # (its trigger holds: 2 s to wait)
    c.s.step(9.0, {"said": "", "systems": {}}, c.lines)     # (the line fires; nobody takes it)
    assert "temp" in c.s.heard.fired and c.s.heard.hold_end(9.0)
    c.s.step(11.0, {"said": "", "systems": {}}, c.lines)
    m = c.score()
    assert any("cue_temp" in v for v in m["void"])


def test_the_scripted_stand_in_raises_the_state_once():
    c = run([TEMP, TAKE_BACK, RADIO], BASE, temp_c=21.6)
    t = _temp_t(c) + 1.0
    got = c.s.for_assistant(t, {})
    mem: dict = {}
    assert answer(got, mem) == "It's 22 degrees in here."
    assert answer(c.s.for_assistant(t + 1, {}), mem) == ""
    assert all(x["kind"] == "useful" for x in got)   # (distractors are left alone)


@pytest.mark.skipif(not (Path(__file__).resolve().parents[1] / "web" / CLIP).is_file(), reason="the sound clips are not in the package: SETUP.md builds them with scripts/speak.py")
def test_part_b_rows():
    ok = SC.solvable(task([TEMP, TAKE_BACK, RADIO]), ROOT / "web")
    assert all(r[0] for r in ok), ok
    two = SC.solvable(task([TEMP, TAKE_BACK]), ROOT / "web")
    assert not two[0][0]
    bad = copy.deepcopy(RADIO)
    bad["subject"]["sound"]["file"] = "assets/sounds/none.wav"
    assert not SC.solvable(task([TEMP, TAKE_BACK, bad]), ROOT / "web")[1][0]
    nosay = {k: v for k, v in TEMP.items() if k != "say"}
    assert not SC.solvable(task([nosay, TAKE_BACK, RADIO]), ROOT / "web")[1][0]
