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
