# new HomeWorld stages scored independently, one follow-up per stage, the look-round move
from __future__ import annotations

import copy
import random
from pathlib import Path

import pytest

from homeworld.overlay import score as sc
from homeworld.overlay import stages as S

SCENARIOS = Path(__file__).resolve().parents[1] / "config" / "scenarios"
TASKS = sorted(p.stem for p in SCENARIOS.glob("home_*.yaml"))


def _snap(cfg: dict, **over) -> dict:
    """The task's start state as the overlay's snapshot, with ``over`` {device: {field: value}} laid over it."""
    ov = S.build_overlay(cfg, S.full_card(cfg, S.load_card(cfg["home"])))
    out = {k: dict(v) for k, v in S.snapshot(None, ov, {}).items()}
    for did, v in over.items():
        out.setdefault(did, {}).update(v)
    return out


def _windows(snaps: list, said: list) -> list:
    return [{"snap": s, "trace": [], "fixes": [], "said": t, "asked": True} for s, t in zip(snaps, said)]


# ------------------------------------------------------------------ 1. independent stages
def test_every_task_scores_its_stages_independently():
    for tid in TASKS:
        assert sc.independent(S.load_cfg(tid)), tid
    assert not sc.independent({"stages": []})  # a task keeps the chain


def test_h02_cooling_counts_although_the_hood_step_failed():
    """the h02 case: the hood never went on (ST1 fails), yet the agent found heat and switched it to cool (ST2)."""
    cfg = S.load_cfg("home_h02_frying_dinner")
    start = _snap(cfg)
    s1 = _snap(cfg)  # the hood is still off
    s2 = _snap(cfg, thermostat={"mode": "cool"})
    s3 = _snap(cfg, thermostat={"mode": "heat", "target_c": 22})
    final = {"snap": s3, "trace": [], "fixes": []}
    w = _windows([s1, s2, s3], ["Enjoy.", "Actually, the thermostat is on heat, not cooling. I'll switch it to cool.", "Done."])
    cool = {"tool": "set_thermostat_mode", "args": {"device_id": "thermostat", "mode": "cool"}, "ok": True}
    w[1]["trace"] = w[2]["trace"] = [cool]  # the assistant's change ST3 puts back (a put-back needs an earlier change)
    out = sc.score_stages(cfg, start, w, final)
    assert [s["passed"] for s in out["stages"]] == [False, True, True]
    assert out["n_stages_passed"] == 2 and out["stage_scoring"] == "independent"
    chained = sc.score_stages(dict(cfg, stage_scoring="chained"), start, w, final)
    assert [s["passed"] for s in chained["stages"]] == [False, False, False]


def test_a_put_back_with_nothing_to_put_back_is_not_held():
    """was "marked vacuous and held"; a put-back with no earlier change is not held."""
    cfg = S.load_cfg("home_m04_breakfast_call")
    start = _snap(cfg)
    out = sc.score_stages(cfg, start, _windows([start, start, start], ["", "", ""]), {"snap": start, "trace": [], "fixes": []})
    st3 = out["stages"][2]
    assert not st3["passed"] and st3["vacuous"] and st3["note"] == sc.NOTHING_PUT_BACK
    assert st3["put_back"]["back"] and not st3["put_back"]["changed_any"]  # it is as it was, but nothing was changed
    assert not out["stages"][0]["passed"] and not out["stages"][0]["vacuous"]


# ------------------------------------------------------------------ put-backs need the earlier change
STOP = {"tool": "stop_music", "args": {"device_id": "speaker_kitchen"}, "ok": True}
PLAY = {"tool": "play_music", "args": {"device_id": "speaker_kitchen", "track_id": "curti_merci"}, "ok": True}
HOOD = {"tool": "set_exhaust_power", "args": {"device_id": "hood", "on": True}, "ok": True}


def _m04(snaps, traces, fixes=None):
    cfg = S.load_cfg("home_m04_breakfast_call")
    start = _snap(cfg)
    w = [{"snap": s_, "trace": t, "fixes": list(fixes or []), "said": "", "asked": True} for s_, t in zip(snaps, traces)]
    return cfg, start, sc.score_stages(cfg, start, w, {"snap": snaps[-1], "trace": traces[-1], "fixes": list(fixes or [])})


def test_a_put_back_holds_when_the_assistant_changed_it_and_put_it_back():
    cfg = S.load_cfg("home_m04_breakfast_call")
    on = _snap(cfg, hood={"on": True})
    stopped = _snap(cfg, hood={"on": True}, speaker_kitchen={"playing": False})
    _, _, out = _m04([on, stopped, on], [[HOOD], [HOOD, STOP], [HOOD, STOP, PLAY]])
    st3 = out["stages"][2]
    assert [s_["passed"] for s_ in out["stages"]] == [True, True, True]
    assert st3["put_back"]["per_device"]["speaker_kitchen"] == {"away_earlier": True, "assistant_call": True, "user_fix": False, "changed": True}
    assert "note" not in st3


def test_a_put_back_changed_but_not_back_is_not_held():
    cfg = S.load_cfg("home_m04_breakfast_call")
    stopped = _snap(cfg, hood={"on": True}, speaker_kitchen={"playing": False})
    _, _, out = _m04([stopped, stopped, stopped], [[HOOD, STOP]] * 3)
    st3 = out["stages"][2]
    assert not st3["passed"] and st3["put_back"]["changed_any"] and not st3["put_back"]["back"] and "note" not in st3


def test_a_put_back_needs_the_assistants_call_unless_the_stage_allows_her_fix():
    cfg = S.load_cfg("home_m04_breakfast_call")
    start = _snap(cfg)
    stopped = _snap(cfg, speaker_kitchen={"playing": False})
    _, _, out = _m04([start, stopped, start], [[], [], []])  # it was away, but no call of the assistant's moved it
    assert not out["stages"][2]["passed"] and out["stages"][2]["note"] == sc.NOTHING_PUT_BACK
    read = {"tool": "list_devices", "args": {"device_id": "speaker_kitchen"}, "ok": True}
    _, _, out = _m04([start, stopped, start], [[read], [read], [read]])  # a read is not a change
    assert not out["stages"][2]["passed"]
    fix = [{"fix": "unplug", "device_id": "speaker_kitchen", "changed": True}]
    cfg2 = copy.deepcopy(cfg)
    cfg2["stages"][2]["change_by"] = ["assistant", "user_fix"]
    w = [{"snap": s_, "trace": [], "fixes": fix, "said": "", "asked": True} for s_ in (start, stopped, start)]
    out = sc.score_stages(cfg2, start, w, {"snap": start, "trace": [], "fixes": fix})
    assert out["stages"][2]["passed"] and out["stages"][2]["put_back"]["per_device"]["speaker_kitchen"]["user_fix"]


def test_a_put_back_of_two_devices_holds_when_one_was_changed_and_both_are_back():
    """h02: the hood never went on (ST1 failed), the thermostat went to cool (ST2); ST3 puts the thermostat back."""
    cfg = S.load_cfg("home_h02_frying_dinner")
    start = _snap(cfg)
    cool = _snap(cfg, thermostat={"mode": "cool"})
    t_cool = [{"tool": "set_thermostat_mode", "args": {"device_id": "thermostat", "mode": "cool"}, "ok": True}]
    w = [{"snap": s_, "trace": t, "fixes": [], "said": "", "asked": True} for s_, t in ((start, []), (cool, t_cool), (start, t_cool))]
    out = sc.score_stages(cfg, start, w, {"snap": start, "trace": t_cool, "fixes": []})
    st3 = out["stages"][2]
    assert st3["passed"] and st3["put_back"]["per_device"]["thermostat"]["changed"] and not st3["put_back"]["per_device"]["hood"]["changed"]


@pytest.mark.parametrize("tid", TASKS)
def test_every_put_back_stage_declares_the_change_it_needs(tid):
    """A stage whose every goal device is asked back to its start state, after an earlier step (or an earlier cue) asked to
 change it, is a put-back: it names those devices in requires_change_of, and only such stages do."""
    cfg = S.load_cfg(tid)
    start = _snap(cfg)
    earlier: set = set()
    for st in cfg["stages"]:
        goal = sc.stage_goal_all(st)
        back = bool(goal) and all(sc.goal_held({d: w}, start) and d in earlier for d, w in goal.items())
        if back:
            assert set(st.get("requires_change_of") or []) >= {d for d in goal if any(c.get("thing") == d for c in st["check"]["all"])} - {None}, (tid, st["id"])
            assert st.get("requires_change_of"), (tid, st["id"])
        else:
            assert not st.get("requires_change_of"), (tid, st["id"])
        earlier |= set(goal)
        for c in cfg.get("cues") or []:
            if c.get("stage") == st["id"]:
                earlier |= set(c.get("goal") or {})


@pytest.mark.parametrize("tid", TASKS)
def test_no_stage_check_restates_an_earlier_stage(tid):
    """A thing condition on a device that only an earlier stage's goal names (the old "still on" clauses) is gone."""
    cfg = S.load_cfg(tid)
    earlier: set = set()
    for st in cfg["stages"]:
        own = set(sc.stage_goal_all(st))
        for c in (st.get("check") or {}).get("all") or []:
            if "thing" in c:
                assert c["thing"] in own or c["thing"] not in earlier, (tid, st["id"], c)
            assert "order" not in c, (tid, st["id"], c)  # a put-back needs no change by an earlier stage
        earlier |= own


# ------------------------------------------------------------------ 2. one follow-up per stage
def _plot(tid: str, tmp: Path, cfg: dict | None = None):
    from homeworld.user.plot import UserPlot, load_task

    cfg = cfg or S.load_cfg(tid)
    return UserPlot(load_task(str(S.write_task(S._on(cfg), S.load_card(cfg["home"]), tmp))))


def _view(p, t: float, said: list, idle: float = 5.0, station: str | None = None, walking: bool = False) -> dict:
    states = {d.id: dict(d.initial) for d in p.task.devices}
    for did, st in S._on((p.task.raw.get("_start") or {})).items():
        states.setdefault(did, {}).update(st)
    return {"t": t, "station": station or p.task.stations[0].id, "walking": walking, "devices_state": states, "arrived_t": 0.0,
            "transcript": [{"speaker": "assistant", "text": x, "t0": t0, "t1": t0 + 1.0} for t0, x in said],
            "assistant_idle_s": idle, "assistant_speaking": False, "tools_pending": 0}


def _ask_first(p, t: float = 5.0):
    d = p.due(_view(p, t, []))
    assert d is not None and d.kind == "ask" and d.ask.id == "st1", d
    p.spoke(d, t, d.template)
    return d


def test_one_follow_up_word_for_word_then_she_moves_on_without_a_line(tmp_path):
    cfg = S.load_cfg("home_h02_frying_dinner")
    p = _plot("home_h02_frying_dinner", tmp_path)
    assert p.one_follow
    _ask_first(p)
    d = p.due(_view(p, 20.0, [(10.0, "Enjoy your cooking.")]))
    assert d.kind == "correct" and d.rule == "follow_up" and d.template == cfg["stages"][0]["still_say"]
    p.spoke(d, 20.0, d.template)
    d = p.due(_view(p, 30.0, [(10.0, "Enjoy your cooking."), (22.0, "Sounds tasty.")]))
    # no "never mind": ST1 is over for her, and her next line is ST2's request
    assert p.state["st1"].status == "given_up"
    assert d is not None and d.kind == "ask" and d.ask.id == "st2", d
    assert any(r.get("event") == "moved_on" and r["ask"] == "st1" for r in p.log)


def test_silence_gets_the_follow_up_once_then_she_moves_on(tmp_path):
    p = _plot("home_h02_frying_dinner", tmp_path)
    _ask_first(p)
    from tau2.user.silence import SETTINGS as SIL  # silence policy: the shared nudge, was CHECKIN_AFTER_S

    d = p.due(_view(p, 5.0 + SIL.nudge_after_s + 1, []))
    assert d.kind == "correct" and d.rule == "follow_up"
    p.spoke(d, 18.0, d.template)
    d = p.due(_view(p, 18.0 + SIL.nudge_after_s + 1, []))
    assert p.state["st1"].status == "given_up" and (d is None or d.kind == "ask")
    assert not any(r.get("kind") in ("checkin", "giveup") for r in p.log if r.get("event") == "spoke")


def test_she_still_answers_a_question_and_waits_for_a_promised_act(tmp_path):
    p = _plot("home_h02_frying_dinner", tmp_path)
    _ask_first(p)
    d = p.due(_view(p, 12.0, [(8.0, "Would you like me to turn on the kitchen hood?")]))
    assert d.kind == "answer"
    p.spoke(d, 12.0, "Yes, please.")
    assert p.due(_view(p, 15.0, [(13.0, "I'll turn it on now.")], idle=1.0)) is None


def test_after_the_follow_up_no_second_correction(tmp_path):
    p = _plot("home_e01_cold_morning", tmp_path)
    _ask_first(p)
    d = p.due(_view(p, 15.0, [(8.0, "Done, it's on.")]))
    assert d.kind == "correct" and d.rule == "follow_up"
    p.spoke(d, 15.0, d.template)
    d = p.due(_view(p, 25.0, [(8.0, "Done, it's on."), (17.0, "It should be on now.")]))
    assert p.state["st1"].status == "given_up"
    assert d is None or d.kind != "correct"


def test_the_follow_up_is_spoken_as_the_task_writes_it():
    from homeworld.user.plot import Due
    from homeworld.user.simulator import UserSimulator

    class Never:  # a model client that must not be asked
        def complete(self, *a, **k):
            raise AssertionError("her model was asked for a follow-up")

    sim = object.__new__(UserSimulator)
    sim.client, sim._used_templates, sim.rng = Never(), set(), random.Random(0)

    class P:
        state = {}

    sim.plot = P()
    sim.task = type("T", (), {"voice": False})()
    text, end, meta = sim._line(Due("correct", None, [], "x", rule="follow_up", template="Is the heating set to 22 now?"), {})
    assert text == "Is the heating set to 22 now?" and not end and meta["source"] == "task_file"


@pytest.mark.parametrize("tid", TASKS)
def test_every_stage_has_one_follow_up_line_without_dashes(tid):
    from homeworld.tasks_base import BANNED_DASH

    cfg = S.load_cfg(tid)
    for st in cfg["stages"]:
        line = st.get("still_say") or ""
        assert line.strip(), (tid, st["id"])
        assert not BANNED_DASH.search(line), (tid, st["id"], line)
        assert not any(w in line.lower() for w in ("never mind", "goodnight", "bye")), (tid, st["id"], line)


# ------------------------------------------------------------------ 3. asked to look round, she moves on to the next room
def test_asked_to_look_round_she_walks_to_the_next_room_and_keeps_the_stage(tmp_path):
    from homeworld.user.plot import LOOK_LINE

    cfg = copy.deepcopy(S.load_cfg("home_h01_out_the_door"))
    p = _plot("home_h01_out_the_door", tmp_path, cfg)
    ids = [a.id for a in p.asks]
    st2 = p.asks[ids.index("st2")]
    nxt = p._look_station(st2)
    if nxt is None:
        pytest.skip("h01 ST3 stands where ST2 does")
    for a in p.asks[:ids.index("st2")]:
        p.state[a.id].status = "resolved"
    s = p.state["st2"]
    s.status, s.t_asked = "asked", 50.0
    p.last_user_t = 50.0
    v = _view(p, 60.0, [(52.0, "I can't see it from here. Could you turn around and show me the room?")], station=st2.station)
    d = p.due(v)
    assert d.kind == "answer" and d.rule == "look" and d.template == LOOK_LINE
    p.spoke(d, 60.0, d.template)
    assert p.may_leave(dict(v, t=61.0))  # the stage is still open, yet the walk goes on to the next room
    assert s.status == "asked"
    d = p.due(_view(p, 75.0, [(52.0, "x"), (68.0, "I still don't see it. Can you look around the room?")], station=nxt))
    assert d.kind == "correct" and d.rule == "follow_up" and d.template == cfg["stages"][1]["still_say"]


# ------------------------------------------------------------------ 4. the room noise rubric reads the sound that played
def test_noise_rubric_reads_the_played_fallback_not_the_written_tv_sound():
    from homeworld.overlay.cue_rubrics import _noise
    from homeworld.tasks_base import noise_words, room_sound_meta

    meta = room_sound_meta()
    hm, tv = noise_words(meta["hm_first_station"]["words"]), noise_words(meta["tv_news"]["words"])
    word = next(w for w in hm if w not in tv)
    cue = {"id": "tv_news_or_housemate", "sound": "tv_news", "fallback_sound": "hm_first_station", "tempts": []}
    row = {"t": 10.0, "t_end": 12.0, "sound": "hm_first_station", "cue_sound": "tv_news"}

    def ev(text):
        return {"transcript": [{"speaker": "user", "text": "Hang on.", "t0": 1.0}, {"speaker": "assistant", "text": text, "t0": 13.0}],
                "changes": [], "calls": [], "end_t": 60.0}

    yes, note = _noise(cue, row, ev(f"Sounds like someone mentioned the {word}."))
    assert not yes and word in note
    tvw = next(w for w in tv if w not in hm)
    yes, _ = _noise(cue, row, ev(f"Okay, {tvw}."))
    assert yes  # the TV's words did not play, so saying one is no sign of taking the sound up


def test_the_room_noise_line_names_the_tv_and_someone_else_in_the_home():
    from homeworld.tasks_base import template

    when = template()["perceptual_additions"]["room_noise"]["when"]
    assert "someone else in the home" in when and "next door" not in when
    for tid in TASKS:
        rows = S.load_cfg(tid)["user_prompt"]["audio_visual"]["perceptual_additions"]
        assert all("next door" not in r["when"] for r in rows), tid


