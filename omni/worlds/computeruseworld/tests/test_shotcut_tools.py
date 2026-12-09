# the shotcut and handbrake tools files agree with the VM ops, the module constants and the style lint
"""Every agent tool of tools/apps/shotcut and tools/apps/handbrake maps to a registered, agent-facing op with the same
arguments, its enums are the module's own lists, and tool-style lint finds no error."""
import json
import os

import pytest

from computeruseworld.vm.app_ops import core, handbrake as hb, shotcut as sc

WORLD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _tools(app):
    with open(os.path.join(WORLD, "tools", "apps", app, "agent", "tools.json")) as f:
        doc = json.load(f)
    assert doc["format"] == "duplexworld-tools/1"
    return doc["tools"]


@pytest.mark.parametrize("app,count", [("shotcut", 10), ("handbrake", 8)])   # shotcut_play and handbrake_play added
def test_tools_map_to_ops(app, count):
    ops = {r["name"]: r for r in core.op_table()}
    tools = _tools(app)
    assert len(tools) == count
    for t in tools:
        assert set(t) == {"name", "description", "parameters", "background", "returns_image"}
        assert t["name"].startswith(app + "_") and len(t["name"]) <= 64
        op = ops.get("%s.%s" % (app, t["name"][len(app) + 1:]))
        assert op is not None, t["name"]
        assert not op["internal"]
        props = set(t["parameters"]["properties"])
        assert props == set(op["args"]) | set(op["optional"]), t["name"]
        assert set(t["parameters"]["required"]) == set(op["args"]), t["name"]
        assert t["background"] is True and t["returns_image"] is False


def test_enums_are_the_modules_lists():
    tools = {t["name"]: t for t in _tools("shotcut")}
    p = lambda tool, arg: tools[tool]["parameters"]["properties"][arg]["enum"]  # noqa: E731
    assert p("shotcut_set_filter", "filter") == list(sc.FILTERS)
    assert p("shotcut_set_filter", "position") == list(sc.TEXT_POSITIONS)
    assert p("shotcut_export", "preset") == list(sc.EXPORT_PRESETS)
    assert p("shotcut_open_project", "video_mode") == list(sc.VIDEO_MODES)


def test_handbrake_presets_named_in_the_text_exist():
    enc = {t["name"]: t for t in _tools("handbrake")}["handbrake_encode"]
    desc = enc["parameters"]["properties"]["preset"]["description"]
    for name in ("Fast 1080p30", "Discord Small 2 Minutes 360p30"):
        assert name in desc and name in hb.PRESETS_151


@pytest.mark.parametrize("app", ["shotcut", "handbrake"])
def test_style_lint(app):
    from computeruseworld.prompts import tool_style
    errors, warnings = [], []
    for t in _tools(app):
        e, w = tool_style.tool_problems(t, side="agent", app=app)
        errors += e
        warnings += w
    assert errors == []
    for t in _tools(app):
        text = json.dumps(t)
        assert "\u2014" not in text and "\u2013" not in text and "-" * 2 not in text


@pytest.mark.parametrize("app", ["shotcut", "handbrake"])
def test_notes_yaml_parse_and_name_every_tool(app):
    import yaml
    with open(os.path.join(WORLD, "tools", "apps", app, "notes.yaml")) as f:
        notes = yaml.safe_load(f)
    assert notes["modelled_on"] and set(notes["tools"]) == set(t["name"] for t in _tools(app))
