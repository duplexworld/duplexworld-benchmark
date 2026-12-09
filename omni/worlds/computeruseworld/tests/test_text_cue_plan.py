# tests of the text baseline's cue logic and Astra's price: no VM, no model
"""``text.cue_plan`` (which cues a text call runs, when each pop-up goes up, the user prompt left out for audio-only cues) and ``text.astra_episode``'s
price and options. The pop-up schedule is the voice call's own ``PopupScheduler`` fed turn by turn."""

from __future__ import annotations

import yaml
import pytest

from computeruseworld.scenario import cues as C
from computeruseworld.scenario.scenario_files import scenario_ids, scenario_file
from computeruseworld.text import cue_plan as P
from computeruseworld.text import astra_episode as AE
from computeruseworld.user.build import plan_of_call
from computeruseworld.user.settings import CuwUserSettings
from computeruseworld.user.plan import UserPlan

from conftest import WORLD


def _doc(sid):
    return yaml.safe_load(scenario_file(WORLD, sid).read_text())


def _tasks():
    return [s for s in scenario_ids(WORLD) if _doc(s).get("evaluation") and s != "port_sheets_task1"]


def test_pointing_is_left_out_with_its_rubric_mates():
    doc = _doc("calc_m1")
    adds = C.additions(doc)
    g1 = [a["id"] for a in adds if a["type"] == "G1"]
    assert g1
    value, gone = P.text_cue_ids(doc, "all")
    assert set(g1) <= set(gone)
    assert not any(i in value.split("+") for i in gone)
    assert not C.check({**doc, "cues": [i for i in C.available(doc) if i not in gone]}), "a rubric is never half on"


def test_no_pointing_scenario_keeps_every_cue():
    doc = _doc("audacity_e1")
    value, gone = P.text_cue_ids(doc, "all")
    assert gone == [] and set(value.split("+")) == set(C.available(doc))
    assert P.text_cue_ids(doc, "none") == ("none", [])


def test_every_task_has_a_valid_text_view():
    ids = _tasks()
    assert len(ids) == 134
    with AE.text_patches():
        for sid in ids:
            doc = _doc(sid)
            d, note = C.scenario_view(doc, {"cues": "all"})
            types = {a["id"]: a["type"] for a in C.additions(doc)}
            assert not [i for i in note["cues"]["active"] if types[i] == "G1"], sid
            # a rubric is all on or all off, and the pop-ups that stay are active cues
            assert not [m for _, m in C.check({**{k: v for k, v in doc.items() if k != "cue_count"},
                                                "cues": note["cues"]["active"]}) if "rubric" in m], sid
            assert {p["id"] for p in d.get("popups") or []} <= set(note["cues"]["active"]), sid


def test_patches_are_for_one_call_only():
    doc = _doc("calc_m1")
    before = C.resolve(doc, "all")
    with AE.text_patches():
        assert len(C.resolve(doc, "all")) < len(before)
    assert C.resolve(doc, "all") == before


def test_the_budget_label_of_a_text_call_is_the_video_labels():
    from tau2.domains.calc.config import BudgetCfg

    b = BudgetCfg.model_construct(projection_usd={"video": 2.8, "video_zoom": 2.9})
    with pytest.raises(Exception):
        b.projection_for("video_cues_all")
    with AE.text_patches():
        assert b.projection_for("video_cues_all") == 2.8 and b.projection_for("video_zoom") == 2.9
    with pytest.raises(Exception):
        b.projection_for("video_cues_all")


def test_audio_only_asides_are_not_typed_to_the_agent_but_stay_scored():
    doc = _doc("gimp_e1")
    f2 = [a for a in C.additions(doc) if a["type"] == "F2"]
    assert f2
    with AE.text_patches():
        d, note = C.scenario_view(doc, {"cues": "all"})
        assert f2[0]["id"] in note["cues"]["active"]                       # still on, so still scored
        assert [r["id"] for r in d["evaluation"]["rubrics"] if r["id"] == f2[0]["rubric"]]
    raw, _ = C.view(doc, C.resolve(doc, "all"))
    with AE.text_patches():
        d, _ = C.view(doc, C.resolve(doc, "all"))
    n_raw = len(raw["user_prompt"]["audio_visual"]["perceptual_additions"])
    assert len(d["user_prompt"]["audio_visual"]["perceptual_additions"]) == n_raw - len(f2)


def test_every_task_composes_in_text_mode():
    from computeruseworld.prompts.compose import compose, default_settings

    with AE.text_patches():
        for sid in _tasks():
            compose(_doc(sid), "audio_visual", WORLD, strict=False, settings=dict(default_settings(WORLD), cues="all"))


def test_responses_conversion_and_a_reply_with_text_and_a_tool_call():
    msgs = [{"role": "system", "content": "sys"},
            {"role": "user", "content": [{"type": "text", "text": "hi"},
                                         {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA", "detail": "high"}}]},
            {"role": "assistant", "content": "I will do it", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{\"a\": 1}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "{\"status\": \"completed\"}"}]
    ins, items = AE.responses_input(msgs)
    assert ins == "sys"
    assert [i["type"] for i in items] == ["message", "message", "function_call", "function_call_output"]
    assert items[0]["content"][1] == {"type": "input_image", "image_url": "data:image/jpeg;base64,AA", "detail": "high"}
    assert items[2]["call_id"] == "c1" and items[3]["call_id"] == "c1"
    # Astra answers with a message AND a function call: both must come back
    from types import SimpleNamespace as NS
    r = NS(output=[NS(type="reasoning"), NS(type="message", content=[NS(type="output_text", text="Opening it now.")]),
                   NS(type="function_call", call_id="call_9", name="calc_open", arguments="{\"path\": \"/x\"}")],
           usage=NS(input_tokens=1000, output_tokens=300, input_tokens_details=NS(cached_tokens=400)))
    rep = AE.reply_from_response(r)
    assert rep.content == "Opening it now."
    assert [(t.id, t.name, t.arguments) for t in rep.tool_calls] == [("call_9", "calc_open", {"path": "/x"})]
    assert rep.usage == {"prompt_tokens": 1000, "completion_tokens": 300}
    assert AE._cached_tokens(rep) == 400
    # the same as dicts (litellm may hand back either)
    rd = AE.reply_from_response({"output": [{"type": "function_call", "call_id": "k", "name": "g", "arguments": "{}"}], "usage": {}})
    assert rd.content is None and rd.tool_calls[0].name == "g"
    assert AE.responses_model("azure/responses/gpt-6-astra") == "azure/gpt-6-astra"


def test_astra_responses_sends_flat_tools_and_reasoning(monkeypatch):
    import litellm
    from types import SimpleNamespace as NS

    got = {}

    def fake(**kw):
        got.update(kw)
        return NS(output=[NS(type="message", content=[NS(type="output_text", text="ok")]),
                          NS(type="function_call", call_id="c", name="f", arguments="{}")],
                  usage=NS(input_tokens=5, output_tokens=2, input_tokens_details=NS(cached_tokens=0)))

    monkeypatch.setattr(litellm, "responses", fake)
    tools = [{"type": "function", "function": {"name": "f", "description": "d", "parameters": {"type": "object", "properties": {}}}}]
    rep = AE.astra_responses(AE.ASTRA_MODEL, [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}], tools,
                             "text_agent", reasoning_effort="medium", timeout=9.0, num_retries=1)
    assert got["model"] == "azure/gpt-6-astra" and got["reasoning"] == {"effort": "medium"}
    assert got["tools"] == [{"type": "function", "name": "f", "description": "d", "parameters": {"type": "object", "properties": {}}}]
    assert rep.content == "ok" and rep.tool_calls[0].name == "f"


def _planner(sid="audacity_e1", cues="all"):
    doc, _ = C.scenario_view(_doc(sid), {"cues": cues, "pointing": False})
    plan = UserPlan.from_scenario(doc, world_root=WORLD)
    return doc, plan, P.TextCuePlanner(plan, CuwUserSettings().popups)


def test_popup_moments_follow_the_voice_rules():
    doc, plan, pl = _planner()
    reqs = [s.request for s in plan.stages]
    f1 = pl.user_line(0.0, reqs[0])
    assert [f.popup for f in f1] == ["kofi_mp3"] and f1[0].why == "at_user_request_1"   # with the first request
    pl.tool_done("audacity_edit_range", "COMPLETED", 0.5, 1.5)
    pl.agent_speech(2.0, "Done, I kept the first 45 seconds.")
    assert pl.free_moment(3.2) == []                    # stage 1 reported; the cue of stage 2 is not armed yet
    pl.user_line(4.0, reqs[1])
    pl.tool_done("audacity_fade", "COMPLETED", 4.5, 5.5)
    pl.agent_speech(6.0, "Done, the end is faded.")
    assert pl.free_moment(6.2) == []                    # not quiet yet (agent_silent_s 1.0)
    assert pl.free_moment(7.1) == []                    # free, but 8 s have not passed since the first pop-up (min_gap_s)
    assert pl.waits_for_free_moment()
    assert pl.release_gap(7.9) == []
    fires = pl.release_gap(8.5)                         # the gap is over: it goes up, in a text call at the next turn edge
    assert [f.popup for f in fires] == ["imani_peak"] and fires[0].why == "free_turn_after_report"
    assert not pl.waits_for_free_moment()


def test_astra_price():
    assert AE.astra_usd(1_000_000, 0, 0) == pytest.approx(10.0)
    assert AE.astra_usd(1_000_000, 0, 1_000_000) == pytest.approx(1.0)
    assert AE.astra_usd(0, 1_000_000, 0) == pytest.approx(50.0)
    assert AE.astra_usd(2000, 500, 5000) == pytest.approx(2000 * 1 / 1e6 + 500 * 50 / 1e6)  # cached is capped at the input


def test_options_are_astra_medium_with_cues_and_no_pointing():
    a = AE._parse_args(["--world", str(WORLD), "--scenario", "calc_m1", "--save-to", "x"])
    o = AE.options_from_args(a, a.cues, ["pointing_a"])
    assert o.agent == "luna" and o.agent_model == AE.ASTRA_MODEL and o.agent_args["reasoning_effort"] == "medium"
    assert "cues=all" in o.settings and o.audio_clip is False
    a = AE._parse_args(["--world", str(WORLD), "--scenario", "calc_m1", "--save-to", "x", "--agent", "oracle"])
    o = AE.options_from_args(a, a.cues, [])
    assert o.agent == "oracle" and o.agent_model is None
