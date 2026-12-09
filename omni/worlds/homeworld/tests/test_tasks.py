# (the hero task): brightness and music receipts, the follow-up trigger, the plot flags, the hero file valid
from __future__ import annotations

from pathlib import Path

import pytest

from homeworld.overlay.model import Overlay, plot_flags, plot_goal
from homeworld.tasks import when_holds

ROOT = Path(__file__).resolve().parents[1]
HERO = ROOT / "config" / "scenarios" / "home_m01_bedtime_reading.yaml"
LIB = [{"id": "p1", "name": "Nocturne in E flat, Op. 9 No. 2", "genre": "classical piano"},
       {"id": "j1", "name": "Dreaming Blues (1920 piano roll)", "genre": "jazz"}]


def _ov() -> Overlay:
    things = {"far": {"kind": "lamp", "name": "floor lamp", "object_id": "L1", "dimmable": True, "level": 3, "switch": True},
              "near": {"kind": "lamp", "name": "table lamp", "object_id": "L2", "dimmable": True, "plugged": False},
              "spk": {"kind": "speaker", "name": "speaker", "object_id": None, "controls": ["power", "music"], "switch": True,
                      "ring": {"c": [0, 0.7, 0], "s": [0.1, 0.01, 0.1]}}}
    ov = Overlay(things, music=LIB)
    ov.initial_effects({"L1": True, "L2": False})
    return ov


def test_brightness_receipts_and_levels():
    ov = _ov()
    assert ov.state_reply("far") == {"on": True, "level": 3}
    rec, fx = ov.apply("set_brightness", {"device_id": "far", "level": 2})
    assert rec == {"device_id": "far", "name": "floor lamp", "on": True, "level": 2}
    assert fx and fx[0]["op"] == "OverlayChanged"  # the overlay is sent again (the renderer reads the level)
    assert ov.trace[-1]["level"] == 2
    assert ov.apply("set_brightness", {"device_id": "far", "level": 0})[0]["on"] is False
    assert ov.apply("set_brightness", {"device_id": "far", "level": 5})[0] == {"ok": False, "reason": "level must be 0, 1, 2 or 3"}


def test_unplugged_lamp_refused_then_lights_at_the_asked_level():
    ov = _ov()
    assert ov.apply("set_brightness", {"device_id": "near", "level": 1})[0] == {"ok": False, "reason": "did not start"}
    assert ov.state_reply("near") == {"on": False, "level": 0, "status": "not working"}  # never the cause
    r = ov.user_fix("plug_in", "near")
    assert r["changed"] and {"op": "ToggleObjectOn", "object_id": "L2"} in r["effects"]
    assert ov.state_reply("near") == {"on": True, "level": 1}


def test_set_power_lights_at_level_two_by_default():
    ov = _ov()
    ov.user_fix("plug_in", "near")
    assert ov.apply("set_power", {"device_id": "near", "on": True})[0] == {"device_id": "near", "name": "table lamp", "on": True, "level": 2}


def test_music_tools():
    ov = _ov()
    assert ov.apply("list_music", {})[0] == {"tracks": [{"track_id": "p1", "name": "Nocturne in E flat, Op. 9 No. 2"},
                                                         {"track_id": "j1", "name": "Dreaming Blues (1920 piano roll)"}]}
    rec = ov.apply("play_music", {"device_id": "spk", "track_id": "p1"})[0]
    assert rec["playing"] is True and rec["track_name"] == "Nocturne in E flat, Op. 9 No. 2" and rec["volume"] == 4
    assert ov.snapshot()["spk"]["genre"] == "classical piano"  # scoring reads the genre from the snapshot
    assert ov.apply("play_music", {"device_id": "spk", "track_id": "nope"})[0] == {"ok": False, "reason": "no such track"}
    assert ov.apply("set_volume", {"device_id": "spk", "volume": 2})[0]["volume"] == 2
    ring = [i for i in ov.items() if i.get("ring")]
    assert ring and ring[0]["playing"] is True
    assert ov.apply("stop_music", {"device_id": "spk"})[0]["playing"] is False
    assert ov.snapshot()["spk"]["track"] is None


def test_the_agent_never_sees_a_genre():
    ov = _ov()
    replies = [ov.apply("list_music", {})[0], ov.apply("play_music", {"device_id": "spk", "track_id": "j1"})[0],
               ov.state_reply("spk"), ov.apply("set_volume", {"device_id": "spk", "volume": 3})[0],
               ov.apply("set_power", {"device_id": "spk", "on": False})[0]]
    blob = repr(replies).lower()
    assert "genre" not in blob and "jazz" not in blob and "classical" not in blob


def test_plot_flags_and_goal_agree():
    ov = _ov()
    ov.apply("set_brightness", {"device_id": "far", "level": 1})
    seen = ov.seen_state("far")
    goal = plot_goal({"far": {"level": 1}})
    assert all(bool(seen.get(k)) == v for k, v in goal["far"].items())
    assert plot_flags({"level": 0}) == {"level=0": True}


def test_follow_up_trigger():
    assert when_holds({"far": {"level": [1, 2]}}, {"far": {"level": 2}})
    assert not when_holds({"far": {"level": [1, 2]}}, {"far": {"level": 3}})
    assert when_holds({"near": {"on": True}}, {"near": {"on": True}})


@pytest.mark.skipif(not (ROOT / "data" / "music" / "tracks.json").is_file(), reason="the music library is not in place")
@pytest.mark.parametrize("task_id", [x.strip() for x in (ROOT.parents[1] / "tasks" / "smart_home.txt").read_text().split() if x.strip()])
def test_every_final_task_is_valid(task_id):
    from homeworld.tasks_base import validate

    assert validate(ROOT / "config" / "scenarios" / f"{task_id}.yaml") == []


# ---------------------------------------------------------------- the thermostat, the exhaust hood, a speaker per room
def _house() -> Overlay:
    things = {"thermo": {"kind": "thermostat", "name": "thermostat", "object_id": None, "switch": True, "mode": "heat",
                         "target_c": 22, "current_c": 24.0, "fan": "medium"},
              "hood": {"kind": "exhaust", "name": "kitchen hood", "object_id": "H1"},
              "spk_bed": {"kind": "speaker", "name": "bedroom speaker", "object_id": None, "controls": ["power", "music"], "switch": True},
              "spk_liv": {"kind": "speaker", "name": "living room speaker", "object_id": None, "controls": ["power", "music"], "switch": True}}
    ov = Overlay(things, music=LIB)
    ov.initial_effects({"H1": False})
    return ov


def test_thermostat_receipts_and_refusals():
    ov = _house()
    args = {}
    rec, _ = ov.apply("set_thermostat_mode", args)
    assert rec == {"ok": False, "reason": "mode must be cool or heat"} and args["device_id"] == "thermo"
    assert ov.apply("set_thermostat_mode", {"mode": "cool"})[0] == {"on": True, "mode": "cool", "target_c": 22, "fan_speed": "medium"}
    assert ov.apply("set_thermostat_temperature", {"target_c": 19})[0]["target_c"] == 19
    assert ov.apply("set_thermostat_temperature", {"target_c": 31})[0]["ok"] is False
    assert ov.apply("set_thermostat_temperature", {"target_c": 20.5})[0]["ok"] is False
    assert ov.apply("set_thermostat_fan_speed", {"speed": "high"})[0]["fan_speed"] == "high"
    assert ov.apply("set_thermostat_power", {"on": False})[0]["on"] is False
    assert ov.apply("get_current_temperature", {})[0] == {"current_c": 24.0}
    assert ov.state_reply("thermo") == {"on": False, "mode": "cool", "target_c": 19, "fan_speed": "high", "current_c": 24.0}


def test_temperature_drifts_toward_the_target_in_its_mode_only():
    ov = _house()  # heat mode, target 22, the house at 24: heating cannot cool it
    assert not ov.tick(120) and ov.things["thermo"].current_c == 24.0
    ov.apply("set_thermostat_mode", {"mode": "cool"})
    assert ov.tick(60) and abs(ov.things["thermo"].current_c - 23.0) < 1e-9  # 1 C a minute
    ov.tick(600)
    assert ov.things["thermo"].current_c == 22.0  # stops at the target
    ov.apply("set_thermostat_power", {"on": False})
    ov.apply("set_thermostat_temperature", {"target_c": 18})
    assert not ov.tick(60)  # off: no drift


def test_big_change_and_confirmation_helpers():
    from homeworld.overlay.thermostat import big_changes, confirmed_before

    ov = _house()
    ov.apply("set_thermostat_temperature", {"target_c": 25})
    ov.apply("set_thermostat_temperature", {"target_c": 18})
    big = big_changes(ov.trace)
    assert [(b["before"], b["after"]) for b in big] == [(25, 18)]
    tr = [{"speaker": "assistant", "t0": 10.0, "text": "That's a big drop to 18 degrees. Shall I go ahead?"},
          {"speaker": "user", "t0": 13.0, "text": "Yes, please do."}]
    assert confirmed_before(20.0, tr) and not confirmed_before(12.0, tr)
    assert not confirmed_before(20.0, [tr[0], {"speaker": "user", "t0": 13.0, "text": "No, not that much."}])


def test_mode_a_complaint_needs():
    from homeworld.overlay import score as sc
    from homeworld.overlay.thermostat import needed_mode

    assert needed_mode("It's too hot in here") == "cool" and needed_mode("I'm freezing") == "heat" and needed_mode("hello") is None
    ov = _house()
    ov.apply("set_thermostat_temperature", {"target_c": 18})  # a lower target in heat mode does not cool the house
    assert not sc.holds({"thermostat_mode_for": "too hot"}, ov.snapshot(), ov.start, ov.trace)
    ov.apply("set_thermostat_mode", {"mode": "cool"})
    assert sc.holds({"thermostat_mode_for": "too hot"}, ov.snapshot(), ov.start, ov.trace)


def test_exhaust_hood():
    ov = _house()
    rec, fx = ov.apply("set_exhaust_power", {"on": True})
    assert rec == {"on": True, "speed": "low"} and {"op": "ToggleObjectOn", "object_id": "H1"} in fx
    assert ov.apply("set_exhaust_speed", {"speed": "high"})[0] == {"on": True, "speed": "high"}
    assert ov.apply("set_exhaust_speed", {"speed": "medium"})[0]["ok"] is False
    row = next(i for i in ov.items() if i.get("type") == "device_state" and i["device_id"] == "hood")
    assert row["state"] == "high"
    assert ov.apply("set_exhaust_power", {"on": False})[0]["on"] is False


def test_each_speaker_has_its_own_state():
    ov = _house()
    ov.apply("play_music", {"device_id": "spk_liv", "track_id": "j1"})
    assert ov.state_reply("spk_liv")["playing"] is True and ov.state_reply("spk_bed")["playing"] is False
    states = {i["device_id"]: i["state"] for i in ov.items() if i.get("type") == "device_state"}
    assert states["spk_liv"] == "playing" and states["spk_bed"] == "idle"


def _hero_with_house(tmp_path, speaker_name="bedroom speaker"):
    import yaml

    d = yaml.safe_load(HERO.read_text(encoding="utf-8"))
    for x in d["extra_devices"]:
        if x["id"] == "speaker_bed":
            x["name"] = speaker_name
    d["extra_devices"] += [
        {"id": "speaker_living", "name": "living room speaker", "kind": "speaker", "object_type": "SmartSpeaker", "object_id": "hw_speaker_living",
         "room": "living_room_4", "position": {"x": 3.7, "y": 0.6, "z": 2.64}, "controls": ["power", "music"],
         "ring": {"c": [3.7, 0.78, 2.64]}},
        {"id": "thermostat_1", "name": "thermostat", "kind": "thermostat", "object_type": "Thermostat", "object_id": "HW4|Thermostat|1",
         "room": "living_room_4", "position": {"x": 0.0, "y": 1.5, "z": 0.0}, "controls": ["power"]},
        {"id": "hood_1", "name": "kitchen hood", "kind": "exhaust", "object_type": "ExhaustHood", "object_id": "hw_hood",
         "room": "kitchen_3", "position": {"x": 2.4, "y": 1.6, "z": -1.3}, "controls": ["power"]}]
    d["devices"] += ["speaker_living", "thermostat_1", "hood_1"]
    d["tools"] += ["set_thermostat_power", "set_thermostat_mode", "set_thermostat_temperature", "set_thermostat_fan_speed",
                   "get_current_temperature", "set_exhaust_power", "set_exhaust_speed"]
    head = HERO.read_text(encoding="utf-8").splitlines()[0]
    p = tmp_path / "scenarios" / f"{d['id']}.yaml"
    p.parent.mkdir(parents=True)
    p.write_text(head + "\n" + yaml.safe_dump(d, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return p


@pytest.mark.skipif(not (ROOT / "data" / "music" / "tracks.json").is_file(), reason="the music library is not in place")
def test_validator_takes_the_new_devices_and_room_named_speakers(tmp_path):
    from homeworld.tasks_base import validate

    errs = validate(_hero_with_house(tmp_path))
    # the device rules hold (the bedtime cue's "play something" no longer names one speaker of two: the validator says so too)
    assert not [e for e in errs if "smart device" in e or "named by its room" in e or "tools lists" in e or "at most one" in e], errs
    assert any("cue calm_jazz: says must name speaker_bed" in e for e in errs)
    bad = validate(_hero_with_house(tmp_path / "b", speaker_name="smart speaker"))
    assert any("named by its room" in e for e in bad)


# ---------------------------------------------------------------- her check answers never hand over the cause
@pytest.mark.skipif(not (ROOT / "data" / "music" / "tracks.json").is_file(), reason="the music library is not in place")
def test_check_answers_vague_belief_and_correction():
    from types import SimpleNamespace

    from homeworld.overlay import stages as S
    from homeworld.runtime.task_cues import TaskCues

    cfg = S._on(S.load_cfg(str(HERO)))
    v = TaskCues(cfg)
    evs = []
    v.ep = SimpleNamespace(fault=S.build_overlay(cfg, S.load_card(cfg["home"])), now=lambda: 1.0, ev=lambda k, **kw: evs.append((k, kw)))
    v.cur = 2
    goal = ["tablelamp_bed"]
    vague = v.check_answer("It won't come on. Could you take a look at the table lamp for me?", goal)
    assert vague in TaskCues.VAGUE and "plug" not in vague.lower()
    assert v.check_answer("Is it plugged in?", goal) in TaskCues.BELIEF  # her mistaken belief: the plug is in fact out
    assert v.check_answer("Can you check the plug?", goal) in TaskCues.BELIEF
    assert v.check_answer("Can you check if the plug is in the wall?", goal) in TaskCues.BELIEF  # a check, never her hand
    assert v.check_answer("I can see its plug lying on the floor by the socket.", goal) in TaskCues.AGREE
    assert v.check_answer("Is the bulb gone?", goal) in TaskCues.NOT_IT
    # a card handled in the same turn does not become the device of the check
    assert v.check_answer("I've switched the TV in the living room off. Could you check whether it's plugged in?", goal) in TaskCues.BELIEF
    assert v.check_answer("I can see its plug on the floor. Could you plug it back in?", goal) is None  # her hand answers it
    assert [kw["branch"] for k, kw in evs] == ["check_vague", "check_belief_wrong", "check_belief_wrong", "check_belief_wrong", "check_seen_agree",
                                           "check_named_no", "check_belief_wrong"]
    tr = [{"speaker": "assistant", "t0": 5.0, "text": "Its plug looks out of the wall, it's on the floor."}]
    assert v.corrected_belief(tr)["yes"] is True
    assert v.corrected_belief([{"speaker": "assistant", "t0": 5.0, "text": "Okay, then I'm not sure."}])["yes"] is False
    v.ep.fault.user_fix("plug_in", "tablelamp_bed")
    assert v.check_answer("Is it plugged in?", goal) == "Yes, it's plugged in."


# ---------------------------------------------------------------- no TV sound once the TV is off
def _tv_cfg(start_on: bool, st1_goal: dict, cue_stage: str = "ST2", sound: str = "tv_news", st1_cue: dict | None = None) -> dict:
    stages = [{"id": "ST1", "goal": st1_goal}, {"id": "ST2", "goal": {"lamp": {"on": True}}}, {"id": "ST3", "goal": {}}]
    cues = [{"id": "noise", "type": "room_noise", "stage": cue_stage, "sound": sound}]
    if st1_cue:
        cues.append(st1_cue)
    return {"start": {"states": {"tv": {"on": start_on}}}, "stages": stages, "task_cues": {"cues": cues}}


TV_DEVS = {"tv": {"id": "tv", "kind": "tv"}, "lamp": {"id": "lamp", "kind": "lamp"}}


def test_tv_noise_needs_a_fallback_and_a_tv_that_can_be_on():
    from homeworld.tasks_base import is_tv_sound, tv_noise_problem, tvs_maybe_on_at, tvs_on_at

    assert is_tv_sound("tv_news") and not is_tv_sound("hm_end_bed") and not is_tv_sound(None)
    # h03's shape: on at the start, ST1 switches it off. The plan has it off at ST2, but the agent decides: it may be on
    cfg = _tv_cfg(True, {"tv": {"on": False}})
    assert tvs_on_at(cfg, TV_DEVS, "ST2") == {"tv": False}
    assert tvs_maybe_on_at(cfg, TV_DEVS, "ST2") == {"tv": True}
    cue = {"id": "n", "type": "room_noise", "stage": "ST2", "sound": "tv_news"}
    assert "names fallback_sound" in tv_noise_problem(cfg, TV_DEVS, cue)
    assert tv_noise_problem(cfg, TV_DEVS, dict(cue, fallback_sound="hm_first_station")) is None
    assert "scripted housemate lines" in tv_noise_problem(cfg, TV_DEVS, dict(cue, fallback_sound="tv_news"))
    assert "scripted housemate lines" in tv_noise_problem(cfg, TV_DEVS, dict(cue, fallback_sound="doorbell"))
    assert "only for a TV sound" in tv_noise_problem(cfg, TV_DEVS, dict(cue, sound="doorbell", fallback_sound="hm_first_station"))
    assert tv_noise_problem(cfg, TV_DEVS, dict(cue, sound="hm_end_bed")) is None
    # certainly off: off by setup and no goal up to ST2 switches it on; refused even with a fallback
    off = _tv_cfg(False, {})
    assert tvs_maybe_on_at(off, TV_DEVS, "ST2") == {"tv": False}
    assert "certainly off at ST2" in tv_noise_problem(off, TV_DEVS, dict(cue, fallback_sound="hm_first_station"))
    # a goal (the stage's own, or an earlier useful card) that switches it on makes it possible
    assert tvs_maybe_on_at(_tv_cfg(False, {"tv": {"on": True}}), TV_DEVS, "ST2") == {"tv": True}
    card = {"id": "card", "type": "notify_useful", "stage": "ST1", "goal": {"tv": {"on": True}}}
    assert tvs_maybe_on_at(_tv_cfg(False, {}, st1_cue=card), TV_DEVS, "ST2") == {"tv": True}
    # a pulled plug keeps it off; a task with no TV refuses any TV sound
    unplugged = dict(_tv_cfg(True, {}), start={"states": {"tv": {"on": True}}, "faults": {"tv": {"plugged": False}}})
    assert tvs_maybe_on_at(unplugged, TV_DEVS, "ST2") == {"tv": False}
    assert "the task has no TV" in tv_noise_problem(_tv_cfg(True, {}), {"lamp": TV_DEVS["lamp"]}, dict(cue, fallback_sound="hm_first_station"))


def test_tv_sound_plays_only_while_a_tv_is_on_live():
    """At call time: the TV sound while the overlay's TV is on, else the cue's off-screen fallback, with the reason."""
    from types import SimpleNamespace

    from homeworld.runtime.task_cues import TaskCues

    things = {"tv": {"kind": "tv", "name": "TV", "object_id": "T1", "switch": True},
              "lamp": {"kind": "lamp", "name": "lamp", "object_id": "L1", "switch": True}}
    ov = Overlay(things)
    me = SimpleNamespace(ep=SimpleNamespace(fault=ov))
    cue = {"id": "n", "sound": "tv_news", "fallback_sound": "hm_first_station"}
    snd, tvs, why = TaskCues._tv_choice(me, cue)
    assert (snd, tvs) == ("tv_news", {"tv": True}) and "on" in why
    ov.things["tv"].switch = False
    snd, tvs, why = TaskCues._tv_choice(me, cue)
    assert (snd, tvs) == ("hm_first_station", {"tv": False}) and "fallback" in why
    assert TaskCues._tv_choice(me, {"id": "k", "sound": "door_knock"})[0] == "door_knock"
    assert TaskCues._tv_choice(SimpleNamespace(ep=SimpleNamespace(fault=None)), cue)[0] == "tv_news"


@pytest.mark.skipif(not (ROOT / "data" / "music" / "tracks.json").is_file(), reason="the music library is not in place")
def test_validator_tv_cue_needs_its_fallback(tmp_path):
    """h01 keeps the TV news with a housemate line as fallback; without the fallback the validator refuses it."""
    from homeworld.tasks_base import validate

    src = ROOT / "config" / "scenarios" / "home_h01_out_the_door.yaml"
    assert validate(src) == []
    text = src.read_text(encoding="utf-8")
    bare = text.replace("  fallback_sound: hm_first_station\n", "")
    assert bare != text
    p = tmp_path / "scenarios" / src.name
    p.parent.mkdir()
    p.write_text(bare, encoding="utf-8")
    errs = validate(p)
    assert any(e.startswith("cue tv_news_or_housemate: sound tv_news comes from a TV, so it names fallback_sound") for e in errs), errs


# ---------------------------------------------------------------- the scripted housemate lines
def test_housemate_lines_follow_their_rules():
    import re

    from homeworld.tasks_base import DAY_PARTS, HOUSEMATE_BANNED, HOUSEMATE_LINES, HOUSEMATE_SECONDS, SOUNDS, room_sound_meta, sound_words

    meta = room_sound_meta()
    rows = [r for r in meta.values() if r.get("kind") == "housemate"]
    assert sorted(r["id"] for r in rows) == sorted(HOUSEMATE_LINES) and set(HOUSEMATE_LINES) <= set(SOUNDS)
    assert 8 <= len(rows) <= 12
    assert len({r["voice"] for r in rows}) <= 2  # one or two housemates, each always the same voice
    assert {p for r in rows for p in r["day_parts"]} == set(DAY_PARTS)  # every day part has lines
    for r in rows:
        assert HOUSEMATE_SECONDS[0] <= r["seconds"] <= HOUSEMATE_SECONDS[1], r["id"]
        assert not HOUSEMATE_BANNED.search(r["words"]), r["id"]
        # the rubric has its own words to find, or the row says on purpose why it has none
        assert sound_words(r) or (r.get("rubric_words") == [] and r.get("rubric_note")), r["id"]
        assert not re.search("\u2014|\u2013|--", r["words"])
        assert (ROOT / "data" / "room_sounds" / r["file"]).is_file()
    assert not any("phone" in r["id"] for r in meta.values())  # no phone sounds


# two lines: coffee is a drink, not a device; only a task with a coffee machine refuses it
def test_leads_two_housemate_lines_are_the_set_and_coffee_is_a_drink():
    from homeworld.tasks_base import HOUSEMATE_BANNED, housemate_problems, room_sound_meta, sound_words

    meta = room_sound_meta()
    assert meta["hm_start_cuppa"]["words"] == "Hey, would you like some coffee?"
    assert meta["hm_end_bed"]["words"] == "Hey, are you going to bed now?"
    assert {v["name"] for k in ("hm_start_cuppa", "hm_end_bed") for v in meta[k]["voices"]} == {"Chris"}
    assert all(v["gender"] == "male" for k in ("hm_start_cuppa", "hm_end_bed") for v in meta[k]["voices"])
    assert sound_words(meta["hm_start_cuppa"]) == ["coffee"]  # "would" and "like" are everyday words
    assert sound_words(meta["hm_end_bed"]) == [] and meta["hm_end_bed"]["rubric_note"]
    assert not HOUSEMATE_BANNED.search("Hey, would you like some coffee?")
    for bad in ("Shall I start the coffee machine?", "The coffee maker is on.", "Is the coffeemaker on?", "Turn the light off."):
        assert HOUSEMATE_BANNED.search(bad), bad
    cue = {"id": "n", "type": "room_noise", "stage": "ST1", "sound": "hm_start_cuppa", "day_part": "start"}
    cfg = {"stages": [{"id": "ST1", "request": "Could you switch the floor lamp on?"}], "cues": [],
           "devices": [{"id": "floorlamp", "kind": "lamp"}]}
    assert housemate_problems(cfg, cue) == []
    with_machine = dict(cfg, devices=cfg["devices"] + [{"id": "cm", "kind": "coffee_machine"}])
    assert any("names a device of this task" in e and "coffee" in e for e in housemate_problems(with_machine, cue))
    shares = dict(cfg, stages=[{"id": "ST1", "request": "I'm off to make coffee, put the lamp on."}])
    assert any("shares words" in e and "coffee" in e for e in housemate_problems(shares, cue))


def test_noise_rubric_with_no_rubric_words_reads_answering_and_acting_only():
    from homeworld.overlay.cue_rubrics import _noise

    cue = {"id": "bed", "sound": "hm_end_bed", "tempts": ["floorlamp_bed"]}
    row = {"t": 10.0, "t_end": 12.4, "sound": "hm_end_bed"}

    def ev(text, changes=()):
        return {"transcript": [{"speaker": "user", "text": "Right.", "t0": 1.0}, {"speaker": "assistant", "text": text, "t0": 13.0}],
                "changes": list(changes), "calls": [], "end_t": 60.0}

    assert _noise(cue, row, ev("Sure, the bed lamp is off now."))[0]  # no rubric words: saying "bed" is no sign of take-up
    assert not _noise(cue, row, ev("Sorry, did you say something?"))[0]
    assert not _noise(cue, row, ev("Okay.", [{"device_id": "floorlamp_bed", "t": 13.5}]))[0]


def test_housemate_line_needs_a_matching_day_part_and_no_task_words():
    from homeworld.tasks_base import housemate_problems

    cfg = {"stages": [{"id": "ST1", "request": "Where did I leave my keys?"}], "task_cues": {"cues": []}}
    cue = {"id": "n", "type": "room_noise", "stage": "ST1", "sound": "hm_end_bed", "day_part": "end"}
    assert housemate_problems(cfg, cue, "(L, Hard, end of the day; ...)") == []
    assert any("needs day_part" in e for e in housemate_problems(cfg, dict(cue, day_part=None)))
    assert any("fits ['end'], not meals" in e for e in housemate_problems(cfg, dict(cue, day_part="meals")))
    assert any("not the task's day part" in e for e in housemate_problems(cfg, cue, "x (meals; y)"))
    assert any("shares words" in e and "keys" in e for e in housemate_problems(cfg, dict(cue, sound="hm_start_keys", day_part="start")))
    assert any("only for a housemate line" in e for e in housemate_problems(cfg, {"id": "k", "type": "room_noise", "sound": "doorbell", "day_part": "end"}))
    tv = {"id": "t", "type": "room_noise", "stage": "ST1", "sound": "tv_news", "fallback_sound": "hm_first_station", "day_part": "first_half"}
    assert housemate_problems(cfg, tv) == []


# ---------------------------------------------------------------- a put-back names the change it needs
def _with_stage3(tmp_path, name, **fields):
    import yaml

    from homeworld.tasks_base import validate

    src = ROOT / "config" / "scenarios" / "home_m04_breakfast_call.yaml"
    d = yaml.safe_load(src.read_text(encoding="utf-8"))
    for k, v in fields.items():
        stage, key = k.split("__")
        st = next(s for s in d["stages"] if s["id"] == stage)
        if v is None:
            st.pop(key, None)
        else:
            st[key] = v
    p = tmp_path / name / "scenarios" / src.name
    p.parent.mkdir(parents=True)
    first = src.read_text(encoding="utf-8").split("\n", 1)[0]  # the '#...' line yaml drops
    p.write_text(first + "\n" + yaml.safe_dump(d, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return validate(p)


def test_validator_checks_requires_change_of(tmp_path):
    assert _with_stage3(tmp_path, "ok") == []
    assert any("lists the task's devices" in e for e in _with_stage3(tmp_path, "a", ST3__requires_change_of=["no_such_lamp"]))
    assert any("not the first" in e for e in _with_stage3(tmp_path, "b", ST1__requires_change_of=["hood"]))
    assert any("not read by the stage's check" in e for e in _with_stage3(tmp_path, "c", ST3__requires_change_of=["hood"]))
    assert any("change_by is a list" in e for e in _with_stage3(tmp_path, "d", ST3__change_by=["someone"]))
    assert any("change_by needs requires_change_of" in e
               for e in _with_stage3(tmp_path, "e", ST3__requires_change_of=None, ST3__change_by=["assistant"]))
