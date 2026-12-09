# tests of the user's loop 3 parts: the half-duplex user, tics and pauses, the extras' requests
"""Loop 3 of the user, every service faked, no model, VM or TTS:

- the call's user gets half-duplex composition (no F2 line, the F1 line as a correction), in her prompt and in
 her plan's asides;
- the speech inserts' world defaults (no out-of-turn phrase) and no vocal tic inside a request line;
- a scripted "..." pause becomes silence in her audio;
- the six extra scenarios' request lines: what is counted, what is not, what
 their number filters keep, early mentions, a check-in that carries the next request;
- a pop-up's optional banner look.
"""

import dataclasses

import pytest
import yaml
from cuw_user_kit import Driver, ScriptedLine, action, build_user, open_scenario, reply

from computeruseworld.user.plan import UserPlan, check_user_parts
from computeruseworld.user.screen_user import drop_non_latin_words, scrub_dashes, speak_grouped_numbers
from computeruseworld.user.settings import settings_from_mapping
from computeruseworld.user.triggers import PopupScheduler
from computeruseworld.scenario.scenario_files import scenario_file


def _doc(world_root, sid):
    return yaml.safe_load(scenario_file(world_root, sid).read_text(encoding="utf-8"))


def _sched(world_root, sid, **kw):
    plan = UserPlan.from_scenario(_doc(world_root, sid), world_root=world_root, **kw)
    return plan, PopupScheduler(plan, settings_from_mapping({}).popups)


def _filters(text):
    """Her line's text filters before TTS, in the order ``_voice`` runs them."""
    return speak_grouped_numbers(drop_non_latin_words(scrub_dashes(text)))


# == the half-duplex user










# == vocal tics never inside a request line




# == a scripted pause (studio extras U2, ide_multi_3's ticket number)
def _line_duration(sid, text, ms):
    user, state, _ = build_user(sid, ScriptedLine([reply(text)]), overrides={"pauses": {"ellipsis_ms": ms}})
    d = Driver(user, state)
    d.until(lambda t: any(e["kind"] == "user_tts_alignment" for e in t.events), limit=600)
    align = d.events("user_tts_alignment")[0]
    return align["duration_ms"], d.events("user_plan_pause"), align






# == the extras' request lines
















# == a pop-up's banner look


# == app pop-ups: an office bar can be masked now; other apps still have no toast


# == what today's harness can carry, for every scenario file


# == silence policy: while the agent works, her decisions come with the shared silence notes (was the
# busy rule's own check-in after 12 s of agent work, studio extras U1, ide_multi_2's busy note)


# == the harness's hooks
SPEC_POPUPS = "vm.notify:world_popup_plans"  # the 'module:function' world.yaml desktop.hooks.popups should name
SPEC_REGION = "user.regions:region_hook"


def _hook(spec):
    from conftest import DEFAULT_CALL
    from tau2.desktop.call import _import

    return _import(DEFAULT_CALL.world, spec)


@pytest.mark.parametrize("sid", sorted(p.stem for p in (__import__("pathlib").Path(__file__).resolve().parents[1]
                                                      / "config" / "scenarios").rglob("*.yaml")))
def test_the_popups_hook_gives_plans_the_apparatus_accepts(world_root, sid):
    from tau2.domains.calc.apparatus import Apparatus

    doc = _doc(world_root, sid)
    plans = _hook(SPEC_POPUPS)(doc)
    assert sorted(plans) == sorted(p["id"] for p in doc.get("popups") or [])
    checked = Apparatus._check_world_plans(plans)
    for pid, plan in checked.items():
        assert "prime" not in plan
        if plan["via"] == "email":
            assert plan["timeout_s"] == 38.0 and plan["close"]["id_key"] == "alert_id"
        if plan["via"] == "notification":
            assert plan["close"]["argv_template"].count("{id}") == 1 and "timeout_s" not in plan




def test_the_region_hook_reads_each_apps_rectangle_form():
    hook = _hook(SPEC_REGION)
    calc = {"summary": "E1", "rect": [600, 220, 80, 20], "visible": True, "aim": [640, 225]}  # x, y, w, h
    assert hook("calc", calc) == {"visible": True, "box_px": [600, 220, 680, 240], "aim_px": [640, 225], "reason": None}
    shot = {"rect": [1396, 604, 1404, 612], "visible": True, "aim": [1400, 608]}  # x0, y0, x1, y1 (shotcut, live)
    assert hook("shotcut", shot)["box_px"] == [1396, 604, 1404, 612]
    covered = {"rect": [67, 164, 1797, 124], "visible": False, "reason": "covered"}  # writer's bar behind Chrome, live
    assert hook("writer", covered) == {"visible": False, "box_px": None, "aim_px": None, "reason": "covered"}


# == turnComplete + IN_PROGRESS: the agent announced a tool call and has not made it yet, so it is busy
def test_in_progress_makes_the_agent_busy_and_idle_ends_it():
    line = ScriptedLine([reply("Great. Now build the winter timetables, please."), reply(None), reply(None), reply("Is it done yet?")])
    user, state, _ = build_user("writer_h1", line)
    d = Driver(user, state)
    d.until(lambda t: t.chunk.contains_speech, limit=200)
    d.until(lambda t: not t.chunk.contains_speech, limit=400)
    n_calls = len(line.calls)
    d.run(8, "Let me start that build for you. ", interaction_open=True)  # lead-in, then turnComplete IN_PROGRESS
    d.run(40, interaction_open=True)  # the model thinks, no tool call yet
    busy_on = [e for e in d.events("user_plan_busy") if e.get("busy")]
    assert busy_on and "agent_interaction_in_progress" in busy_on[-1]["in_flight"]
    assert user._busy is True
    # the 3.8 plain turnComplete or IDLE closes it: the busy period ends
    d.run(5, interaction_open=False)
    assert user._busy is False
    ended = [e for e in d.events("user_plan_busy") if not e.get("busy")]
    assert ended and ended[-1]["duration_s"] > 7.0


def test_busy_check_in_still_comes_with_the_silence_notes():
    line = ScriptedLine([reply("Great. Now build the winter timetables, please."), reply(None), reply(None), reply("Is it done yet?"), reply("Still there?")])
    user, state, _ = build_user("writer_h1", line)
    d = Driver(user, state)
    d.until(lambda t: t.chunk.contains_speech, limit=200)
    d.until(lambda t: not t.chunk.contains_speech, limit=400)
    for _ in range(8):
        d.step("Let me start that build for you. ", interaction_open=True)
    t_quiet = d.k * 0.2
    d.run(250, interaction_open=True)
    notes = d.events("silence_note")
    assert notes and abs(notes[0]["t_mono"] - (t_quiet + 4.0)) <= 0.21  # the shared silence note, 4 s after the agent's line
    assert d.events("user_plan_busy_checkin")  # the busy check-in rule still fires while the interaction is open
