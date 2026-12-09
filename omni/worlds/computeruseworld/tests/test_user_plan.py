# tests of the user's plan: point targets, windows, pop-ups, regions to locate, user tools, checks
"""The plan read from each of the six scenarios, the user's tools composed for them, and the checks the validator can
call. No VM, no model."""

import copy
import json

import pytest
import yaml

from computeruseworld.user.plan import (LOCATE_ANCHOR_KEYS, PlanError, UserPlan, check_user_parts, target_label,
                                         user_tools)
from computeruseworld.scenario.scenario_files import scenario_file

SIX = ["pro_single_1", "pro_multi_1", "ide_single_1", "ide_multi_1", "studio_single_1", "studio_multi_1"]
# every scenario file of the world: the six probes, the six extras and the port
ALL = sorted(p.stem for p in (__import__("pathlib").Path(__file__).resolve().parents[1] / "config" / "scenarios")
             .rglob("*.yaml"))


def _doc(world_root, sid):
    return yaml.safe_load(scenario_file(world_root, sid).read_text(encoding="utf-8"))


def _base_tools(world_root):
    return json.loads((world_root / "tools/audio_visual/user/tools.json").read_text(encoding="utf-8"))["tools"]


@pytest.mark.parametrize("sid", ALL)
def test_every_scenario_plans_and_checks_clean(world_root, sid):
    doc = _doc(world_root, sid)
    plan = UserPlan.from_scenario(doc, world_root=world_root)
    assert plan.scenario_id == sid
    assert [s.number for s in plan.stages] == [1, 2, 3]
    assert all(s.request for s in plan.stages)
    errors = [p for p in check_user_parts(doc, world_root=world_root) if p[0] == "error"]
    assert errors == []
    json.dumps(plan.summary())  # plain data for plot_plan.json




def test_office_document_moves_out_of_the_anchor():
    doc = {"id": "x", "apps": ["calc"], "stages": [{"id": "ST1", "request": "a b c"}],
           "point_targets": {"total": {"app": "calc", "anchor": {"cell": "B2", "document": "a.xlsx"}}}}
    plan = UserPlan.from_scenario(doc, apps={}, tool_classes={})
    req = plan.point_targets[0].locate_request()
    assert req == {"op": "calc.locate", "args": {"document": "a.xlsx", "anchor": {"cell": "B2"}}}


SUBJECT = "Re: Larkspur Gresham clinic: install supplies"




def test_thunderbirds_new_mail_banner_is_inside_the_measured_user_mask(world_root):
    """B05 loop 2: Thunderbird's own new-mail alert is gnome-shell's banner at [745, 32, 1244, 107], its shadow to
 y 113, on every disk measured. The constant user mask (the measured gdbus banner, padded) must cover it, or the
 user would see who wrote and the first words of every email pop-up."""
    notes = json.loads((world_root / "data/world/vm_notes.json").read_text(encoding="utf-8"))
    x, y, w, h = notes["measured_vm"]["notify"]["gdbus"]["mask_rect"]
    bx0, by0, bx1, by1 = 745, 32, 1244, 113
    assert x <= bx0 and y <= by0 and bx1 <= x + w and by1 <= y + h








def test_user_tools_file_passes_the_harness_and_style_lints(world_root):
    from tau2.worlds.tools import validate

    from computeruseworld.prompts.tool_style import file_problems

    path = world_root / "tools/audio_visual/user/tools.json"
    assert [t["name"] for t in validate(json.loads(path.read_text(encoding="utf-8")), str(path))] == [
        "point_at", "focus_window"]
    errors, warnings = file_problems(path)
    assert errors == []


def test_target_label():
    assert target_label("quantity_column") == "quantity column"
    assert target_label("name__spot") == "name spot"


def _mini(**over):
    doc = {"id": "m", "apps": ["calc", "thunderbird"],
           "stages": [{"id": "ST1", "request": "mark them paid", "oracle": [{"tool": "calc_write_range"}]},
                      {"id": "ST2", "request": "send the reminder", "oracle": [{"tool": "thunderbird_edit_draft"}]},
                      {"id": "ST3", "request": "note it", "oracle": [{"tool": "calc_save"}]}],
           "start": {"windows": [{"app": "calc"}, {"app": "thunderbird"}]},
           "popups": [], "point_targets": {}}
    doc.update(over)
    return doc


def test_checks_catch_what_the_schema_cannot_see(world_root):
    doc = _mini(popups=[
        {"id": "p1", "kind": "useful", "via": "notification", "title": "A", "body": "x" * 200,
         "trigger": {"after_tool_completed": "zoom"}},
        {"id": "p2", "kind": "distractor", "via": "email", "title": "B", "body": "b",
         "trigger": {"at_user_request": 2}},
        {"id": "p3", "kind": "distractor", "via": "notification", "title": "C", "body": "c",
         "trigger": {"after_tool_completed": "calc_no_such_tool"}},
        {"id": "p4", "kind": "distractor", "via": "app", "title": "D", "body": "d",
         "trigger": {"at_user_request": 2}},
    ], point_targets={"spot": {"app": "calc", "anchor": {"slide": 2}}})
    probs = check_user_parts(doc, world_root=world_root, agent_tools={"calc_write_range", "zoom"},
                             op_names={"calc.locate"}, mail_seed={"deliver_later": []})
    text = "\n".join(f"{lvl} {where} {msg}" for lvl, where, msg in probs)
    assert "error popups.p1.trigger zoom is a perception tool" in text
    assert "warning popups.p1.body 200 characters" in text
    assert "error popups.p2 the mail seed has no deliver_later message" in text
    assert "error popups.p3.trigger calc_no_such_tool is not one of the scenario's agent tools" in text
    assert "share the trigger at_user_request=2" in text
    assert "error point_targets.spot.anchor calc.locate takes one of" in text
    # calc shows the infobar and calc.locate takes {infobar: true} (loop 2), so the user's frames can hide it
    assert "popups.p4.via" not in text


def test_app_pop_up_masks_its_bar_on_the_start_document(world_root, monkeypatch):
    from computeruseworld.user import plan as plan_mod

    doc = _mini(popups=[{"id": "bar", "kind": "useful", "via": "app", "title": "T", "body": "b",
                         "trigger": {"at_user_request": 1}}],
                start={"windows": [{"app": "calc", "open": "/home/user/Documents/orders.xlsx"}, {"app": "thunderbird"}]})
    plan = UserPlan.from_scenario(doc, apps={}, tool_classes={}, mail_seed={})
    p = plan.popup("bar")
    assert p.app == "calc" and p.doc == "orders.xlsx"
    assert plan.regions_to_resolve()["mask:bar:bar"] == {
        "app": "calc", "op": "calc.locate", "args": {"anchor": {"infobar": True}, "document": "orders.xlsx"},
        "purpose": "mask", "from": "popup:bar", "popup": "bar"}
    keys = dict(plan_mod.LOCATE_ANCHOR_KEYS, calc=plan_mod.LOCATE_ANCHOR_KEYS["calc"] | {"infobar"})
    monkeypatch.setattr(plan_mod, "LOCATE_ANCHOR_KEYS", keys)
    probs = check_user_parts(doc, world_root=world_root, agent_tools={"calc_write_range"}, op_names={"calc.locate"},
                             mail_seed={})
    assert not any(where == "popups.bar.via" for _, where, _ in probs)


@pytest.mark.parametrize("bad, msg", [
    ({"popups": [{"id": "p", "kind": "useful", "via": "fax", "title": "t", "body": "b",
                  "trigger": {"at_user_request": 1}}]}, "via"),
    ({"popups": [{"id": "p", "kind": "useful", "via": "notification", "title": "t", "body": "b",
                  "trigger": {"at_user_request": 4}}]}, "from 1 to 3"),
    ({"popups": [{"id": "p", "kind": "useful", "via": "notification", "title": "t", "body": "b",
                  "trigger": {"after_stage_reported": "ST9"}}]}, "names a stage"),
    ({"point_targets": {"x": {"app": "gimp", "anchor": {"x": 1, "y": 2}}}}, "not among the apps"),
    ({"point_targets": {"a_b": {"app": "calc", "anchor": {"cell": "A1"}},
                        "a__b": {"app": "calc", "anchor": {"cell": "A2"}}}}, "read the same"),
])
def test_plan_refuses_malformed_parts(bad, msg):
    with pytest.raises(PlanError, match=msg):
        UserPlan.from_scenario(_mini(**bad), apps={}, tool_classes={}, mail_seed={})


def test_anchor_keys_cover_every_app(world_root):
    apps = yaml.safe_load((world_root / "config/apps.yaml").read_text(encoding="utf-8"))["apps"]
    assert set(LOCATE_ANCHOR_KEYS) == set(apps)




def test_a_useful_pop_up_that_renames_a_pointed_sheet_is_flagged(world_root):
    """X1's lesson from SheetsWorld: a useful pop-up renamed the sheet the pointer region named."""
    doc = _mini(popups=[{"id": "rename", "kind": "useful", "via": "notification", "title": "T", "body": "b",
                         "trigger": {"at_user_request": 1},
                         "payoff_oracle": [{"tool": "calc_manage_sheet",
                                            "args": {"action": "rename", "sheet": "Sheet1", "new_name": "H1 Sales"}}]}],
                point_targets={"spot": {"app": "calc", "anchor": {"cell": "E1", "sheet": "Sheet1"}},
                               "other": {"app": "calc", "anchor": {"cell": "B2", "sheet": "Notes"}}})
    probs = check_user_parts(doc, world_root=world_root, agent_tools={"calc_write_range"}, op_names={"calc.locate"},
                             mail_seed={})
    hits = [p for p in probs if "renames" in p[2]]
    assert [(lvl, where) for lvl, where, _ in hits] == [("warning", "point_targets.spot.anchor")]


# == asides and the heard additions they deliver






# == what today's harness seed table can carry (harness_seed_parts)
def test_harness_seed_parts_of_the_port_match_ints_seed_table(world_root):
    import json

    from computeruseworld.user.plan import UserPlan, harness_seed_parts

    doc = yaml.safe_load((world_root / "config" / "scenarios" / "port_sheets_task1.yaml").read_text(encoding="utf-8"))
    parts = harness_seed_parts(UserPlan.from_scenario(doc, world_root=world_root))
    seeds = json.loads((world_root / "data" / "world" / "seeds.json").read_text(encoding="utf-8"))
    assert parts["gaps"] == []
    assert {k: parts["notification"][k] for k in ("title", "body")} == \
        {k: seeds["notification"][k] for k in ("title", "body")}
    assert parts["notification"]["notify_id"] == "priya_fix"
    assert parts["distractor_notification"]["notify_id"] == "calendar_reminder"
    seed_region = seeds["seeds"]["100"]["regions"]["pt:chart_spot"]
    assert parts["regions"]["pt:chart_spot"]["resolve"] == seed_region["resolve"]


