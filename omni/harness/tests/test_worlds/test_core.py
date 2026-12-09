# tests of tau2.worlds (load, settings, prompts, tools and adapters) on the example world
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from tau2.worlds import (WorldError, activate, build_prompts, experiment_dir, find_world, load_tools, load_world,
                         mode, resolve_settings, run_entry, settings_label, to_anthropic, to_gemini,
                         to_openai_chat, to_openai_realtime, validate)

EXAMPLE = Path(__file__).parent / "example_world"


@pytest.fixture
def world():
    return load_world(EXAMPLE)


def test_load_and_find(world, monkeypatch):
    assert world.name == "exampleworld" and world.runtime == "external" and world.settings["video"] is True
    monkeypatch.setenv("DWO_WORLDS", str(EXAMPLE.parent))
    assert find_world("example_world").root == world.root
    assert find_world(EXAMPLE).name == "exampleworld"


def test_bad_world(tmp_path):
    with pytest.raises(WorldError, match="is not a world"):
        load_world(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "world.yaml").write_text("world: {name: x, runtime: desktop_vm}\nsettings: {video: true}\n")
    with pytest.raises(WorldError, match="audio_visual"):
        load_world(tmp_path)


def test_settings_overrides_and_labels(world):
    s = resolve_settings(world, ["zoom=true"])
    assert s["zoom"] is True and mode(s) == "audio_visual" and settings_label(world, s) == "video_zoom"
    assert settings_label(world, resolve_settings(world)) == "video"
    v = resolve_settings(world, {"audio_visual": "false"})
    assert mode(v) == "voice" and settings_label(world, v) == "voice"
    with pytest.raises(WorldError, match="no setting"):
        resolve_settings(world, ["colour=red"])
    with pytest.raises(WorldError, match="true or false"):
        resolve_settings(world, ["zoom=maybe"])
    assert experiment_dir(world, "task1_scenario1", s, "run1") == EXAMPLE.resolve() / \
        "experiments/scenarios/task1_scenario1/video_zoom/run1"


def test_prompts_audio_visual(world):
    p = build_prompts(world, "task1_scenario1", resolve_settings(world))
    assert p.mode == "audio_visual"
    assert "You help the user tidy a shared to-do list." in p.agent_system and "{world_policy}" not in p.agent_system
    assert "## Sharing Your Screen" in p.user_system
    assert p.user_system.index("## Sharing Your Screen") < p.user_system.index("\nRemember: The goal")
    assert "<scenario>" in p.user_system and "Persona:" in p.user_system and "A busy parent." in p.user_system
    assert "Domain: to-do list" in p.user_system and "# Scenario: tidy the list" not in p.user_system
    assert p.scenario_files == {"lines.yaml": "opening: Hi there.\n"}
    assert p.reminder.startswith("REMINDER:") and "{conversation_history}" in p.interruption
    assert all(Path(f).is_file() for f in p.sources) and p.manifest()["mode"] == "audio_visual"


def test_prompts_without_world_guidelines(world, tmp_path):
    copy = tmp_path / "w"
    shutil.copytree(EXAMPLE, copy)
    (copy / "prompts/audio_visual/world/user/world_guidelines.md").unlink()
    p = build_prompts(load_world(copy), "task1_scenario1", resolve_settings(world))
    assert "{world_guidelines}" not in p.user_system
    before = p.user_system[:p.user_system.index("\nRemember: The goal")]
    assert before.endswith("information\"\n") and not before.endswith("\n\n")


def test_voice_mode_needs_voice_prompts(world):
    with pytest.raises(WorldError, match="voice"):
        build_prompts(world, "task1_scenario1", resolve_settings(world, ["audio_visual=false"]))


def test_unknown_scenario(world):
    with pytest.raises(WorldError, match="no scenario"):
        build_prompts(world, "task9_scenario9", resolve_settings(world))


def test_tools_gating_and_adapters(world):
    off = load_tools(world, resolve_settings(world))
    assert [t["name"] for t in off.agent] == ["remove_item"] and [t["name"] for t in off.user] == ["point_at"]
    on = load_tools(world, resolve_settings(world, ["zoom=true"]))
    assert [t["name"] for t in on.agent] == ["remove_item", "zoom"]
    g = to_gemini(on.agent)[0]["functionDeclarations"]
    assert g[0]["behavior"] == "NON_BLOCKING" and g[1]["behavior"] == "BLOCKING"
    assert g[1]["parametersJsonSchema"]["properties"]["region"]["maxItems"] == 4
    assert to_openai_chat(on.agent)[0]["function"]["parameters"] == on.agent[0]["parameters"]
    assert to_openai_realtime(on.agent)[0]["name"] == "remove_item"
    assert to_anthropic(on.agent)[1]["input_schema"] == on.agent[1]["parameters"]


def test_validate_rejects_unportable_schema():
    bad = {"format": "duplexworld-tools/1", "tools": [{"name": "x", "description": "d", "parameters": {
        "type": "object", "properties": {"a": {"type": "string", "pattern": "^a"}}, "required": []},
        "background": False, "returns_image": False}]}
    with pytest.raises(WorldError, match="not allowed"):
        validate(bad, "bad")
    with pytest.raises(WorldError, match="not a"):
        validate({"tools": []}, "bad")


def test_activate_and_entry(world):
    mod = activate(world)
    assert mod.__name__ == "exampleworld"
    assert run_entry(world)(world, "task1_scenario1", resolve_settings(world)) == {
        "world": "exampleworld", "scenario": "task1_scenario1", "zoom": False}


def test_every_tools_file_follows_the_format():
    """The harness's own tools files, and every world's, are in the neutral format."""
    root = Path(__file__).resolve().parents[2]
    files = list((root / "tools").rglob("tools.json"))
    worlds = root.parent / "worlds"
    if worlds.is_dir():
        files += list(worlds.glob("*/tools/*/*/tools.json"))
    for f in files:
        validate(json.loads(f.read_text()), str(f))


def test_label_settings_and_scenario_guidelines(tmp_path):
    copy = tmp_path / "w"
    shutil.copytree(EXAMPLE, copy)
    cfg = (copy / "config/world.yaml").read_text().replace("  entry: user:run\n", "  entry: user:run\n  label_settings: [video]\n")
    (copy / "config/world.yaml").write_text(cfg)
    w = load_world(copy)
    assert settings_label(w, resolve_settings(w, ["zoom=true"])) == "video"
    (copy / "prompts/audio_visual/scenarios/task1_scenario1/world_guidelines.md").write_text("## Holding Your Phone\n- x\n")
    p = build_prompts(w, "task1_scenario1", resolve_settings(w))
    assert "## Holding Your Phone" in p.user_system and "## Sharing Your Screen" not in p.user_system
    assert not any(k.endswith("lines.yaml") for k in p.sources) and any(k.endswith("lines.yaml") for k in p.extra_sources)


def test_voice_label_settings(tmp_path):
    """world.voice_label_settings names voice-mode settings that make a different condition; a world
 without the key keeps the plain voice label."""
    copy = tmp_path / "w"
    shutil.copytree(EXAMPLE, copy)
    w = load_world(copy)
    assert settings_label(w, resolve_settings(w, ["audio_visual=false", "zoom=true"])) == "voice"
    cfg = (copy / "config/world.yaml").read_text().replace("  entry: user:run\n",
                                                            "  entry: user:run\n  voice_label_settings: [zoom]\n")
    (copy / "config/world.yaml").write_text(cfg)
    w = load_world(copy)
    assert settings_label(w, resolve_settings(w, ["audio_visual=false", "zoom=true"])) == "voice_zoom"
    assert settings_label(w, resolve_settings(w, ["audio_visual=false", "zoom=false"])) == "voice"


def test_run_call_passes_live_and_name(world, tmp_path, monkeypatch):
    from tau2.worlds import run_call

    def entry(w, scenario, settings, *, live, name):
        return {"scenario": scenario, "live": live, "name": name, "zoom": settings["zoom"]}

    activate(world)  # registers the example world's package, so this test also passes alone
    import exampleworld.user as u

    monkeypatch.setattr(u, "run", entry)
    assert run_call(world, "task1_scenario1", ["zoom=true"], name="c1") == {
        "scenario": "task1_scenario1", "live": False, "name": "c1", "zoom": True}
    assert run_call(world)["scenario"] == "task1_scenario1"  # world.default_scenario
    bare = tmp_path / "w"
    shutil.copytree(EXAMPLE, bare)
    cfg = bare / "config/world.yaml"
    cfg.write_text(cfg.read_text().replace("  default_scenario: task1_scenario1\n", ""))
    with pytest.raises(WorldError, match="default_scenario"):
        run_call(load_world(bare))



def _template_world(tmp_path, guidelines, user_prompt_yaml, extra=""):
    """The example world in the template form: guidelines with {{blanks}}, and the scenario's config file holding the
 user's fields under user_prompt (plus ``extra``, more top-level YAML)."""
    copy = tmp_path / "tw"
    shutil.copytree(EXAMPLE, copy)
    scen = copy / "prompts/audio_visual/scenarios/task1_scenario1"
    (scen / "scenario.md").unlink()
    (scen / "persona.md").unlink()
    body = "".join("    " + line + "\n" if line.strip() else "\n" for line in user_prompt_yaml.splitlines())
    (copy / "config/scenarios").mkdir(parents=True, exist_ok=True)
    (copy / "config/scenarios/task1_scenario1.yaml").write_text(
        "scenario: 1\nevaluation:\n  stages: []\nuser_prompt:\n  audio_visual:\n" + body + extra)
    (copy / "prompts/audio_visual/world/user/world_guidelines.md").write_text(guidelines)
    return load_world(copy)


_GUIDELINES = """# World Guidelines: Kitchen
<!-- authors' note, never sent -->
## Instructions
You are playing the role of {{role}}.
Your goal: {{goal}}
- When {{stop}}, say goodbye.

## Basics of the world
{{facts}}

## Notes
{{notes}}

Perceptual additions:
{{perceptual_additions}}
"""
_SCENARIO = """# comments are never sent
role: a cook in your own kitchen
goal: >-
  Bake a cake,
  then tidy up.
facts:
  - The oven is on.
  - You have no eggs.
notes:
  - You like it sweet.
perceptual_additions:
  - when: the timer rings
    do: say it can wait.
    times: once
stop: the agent says the cake is ready
"""


def test_user_prompt_fills_the_world_guidelines_inside_the_scenario_block(tmp_path):
    from tau2.worlds import fill_blanks, load_scenario_values

    w = _template_world(tmp_path, _GUIDELINES, _SCENARIO)
    p = build_prompts(w, "task1_scenario1", resolve_settings(w))
    block = p.user_system.split("<scenario>\n", 1)[1].split("\n</scenario>", 1)[0]
    assert block.startswith("# World Guidelines: Kitchen\n## Instructions\n")  # the comment line is gone
    assert "You are playing the role of a cook in your own kitchen." in block
    assert "Your goal: Bake a cake, then tidy up." in block                       # folded text on one line
    assert "- When the agent says the cake is ready, say goodbye." in block
    assert "## Basics of the world\n- The oven is on.\n- You have no eggs.\n" in block
    assert block.endswith("Perceptual additions:\n- When the timer rings, say it can wait. Do this once.")
    assert "{world_guidelines}" not in p.user_system and "{{" not in p.user_system and "<!--" not in p.user_system
    assert p.user_system.count("# World Guidelines: Kitchen") == 1  # the guidelines are not sent twice
    assert any(k.endswith("config/scenarios/task1_scenario1.yaml") for k in p.sources)
    assert "stages" not in p.user_system                                          # only user_prompt is sent
    assert p.scenario_values == load_scenario_values(_SCENARIO)
    assert block == fill_blanks(p.guidelines_template, p.scenario_values)
    assert block == fill_blanks(_GUIDELINES.replace("<!-- authors' note, never sent -->\n", "").strip(),
                                load_scenario_values(_SCENARIO))


def test_the_old_umbrella_name_is_refused_with_its_new_one(tmp_path):
    """"distractors" became "perceptual additions" (useful or distractor); a world that still uses the old
 field or blank is told the new name instead of being sent the old heading."""
    from tau2.worlds import check_scenario_values, fill_blanks, load_scenario_values

    old_values = _SCENARIO.replace("perceptual_additions:", "distractors:")
    with pytest.raises(ValueError, match="scenario field 'distractors' is now 'perceptual_additions'"):
        load_scenario_values(old_values)
    with pytest.raises(ValueError, match="the blank 'distractors' is now 'perceptual_additions'"):
        fill_blanks(_GUIDELINES.replace("{{perceptual_additions}}", "{{distractors}}"), load_scenario_values(_SCENARIO))
    w = _template_world(tmp_path, _GUIDELINES.replace("{{perceptual_additions}}", "{{distractors}}"), old_values)
    with pytest.raises(WorldError, match="is now 'perceptual_additions'"):
        build_prompts(w, "task1_scenario1", resolve_settings(w))
    assert check_scenario_values({"perceptual_additions": ["a line"]})


def test_a_world_hook_fills_the_policy_blanks_per_scenario(tmp_path):
    """world.policy_blanks (B02, ComputerUseWorld): a function of the world package gives the values of the policy's
 {{blanks}} for one scenario and the files they came from; their sha256 go into the sources. Without the key a
 policy with blanks is refused, as before; a hook that cannot compose is a WorldError."""
    import sys

    copy = tmp_path / "hw"
    shutil.copytree(EXAMPLE, copy)
    cfg = (copy / "config/world.yaml").read_text().replace("name: exampleworld", "name: hookworld_x1")
    (copy / "config/world.yaml").write_text(cfg.replace("  entry: user:run\n", "  entry: user:run\n  policy_blanks: parts:blanks\n"))
    part = copy / "prompts/apps/oven.md"
    part.parent.mkdir(parents=True)
    part.write_text("The oven has a dial.")
    (copy / "src/parts.py").write_text(
        "from pathlib import Path\n"
        "def blanks(world, scenario, mode):\n"
        "    if scenario is None:\n"
        "        raise ValueError('no scenario, so no apps')\n"
        "    p = world.path('prompts/apps/oven.md')\n"
        "    return {'app_basics': [p.read_text()]}, [str(p)]\n")
    policy = copy / "prompts/audio_visual/world/agent/world_policy.md"
    policy.write_text(policy.read_text() + "\n## Basics\n{{app_basics}}\n")
    try:
        w = load_world(copy)
        p = build_prompts(w, "task1_scenario1", resolve_settings(w))
        assert "## Basics\n- The oven has a dial." in p.agent_system and "{{" not in p.agent_system
        assert str(part) in p.sources
        # the composed text each blank was filled with is hashed too, so the sources record what was sent
        assert p.sources["policy_blanks:app_basics"] == hashlib.sha256(
            str(["The oven has a dial."]).encode("utf-8")).hexdigest()
        with pytest.raises(WorldError, match="world policy: no scenario, so no apps"):
            build_prompts(w, None, resolve_settings(w))
        (copy / "config/world.yaml").write_text(cfg)
        with pytest.raises(WorldError, match="holds {{blanks}}"):
            build_prompts(load_world(copy), "task1_scenario1", resolve_settings(load_world(copy)))
    finally:
        for name in [n for n in sys.modules if n == "hookworld_x1" or n.startswith("hookworld_x1.")]:
            del sys.modules[name]


def test_a_world_hook_with_a_settings_parameter_gets_the_calls_settings(tmp_path):
    """A policy_blanks hook that takes ``settings`` gets the call's settings (ComputerUseWorld's Visual line)."""
    import sys

    copy = tmp_path / "hs"
    shutil.copytree(EXAMPLE, copy)
    cfg = (copy / "config/world.yaml").read_text().replace("name: exampleworld", "name: hookworld_x2")
    (copy / "config/world.yaml").write_text(cfg.replace("  entry: user:run\n", "  entry: user:run\n  policy_blanks: parts:blanks\n"))
    (copy / "src/parts.py").write_text(
        "def blanks(world, scenario, mode, settings=None):\n"
        "    return {'seen': 'video on' if settings.get('video') else 'video off'}, []\n")
    policy = copy / "prompts/audio_visual/world/agent/world_policy.md"
    policy.write_text(policy.read_text() + "\n## Seen\n{{seen}}\n")
    try:
        w = load_world(copy)
        assert "## Seen\nvideo on" in build_prompts(w, "task1_scenario1", resolve_settings(w)).agent_system
        off = build_prompts(w, "task1_scenario1", resolve_settings(w, ["video=false"]))
        assert "## Seen\nvideo off" in off.agent_system
    finally:
        for name in [n for n in sys.modules if n == "hookworld_x2" or n.startswith("hookworld_x2.")]:
            del sys.modules[name]


def test_user_prompt_has_one_section_per_mode(tmp_path):
    voice = "".join("    " + line + "\n" if line.strip() else "\n" for line in _SCENARIO.replace("a cook", "a baker").splitlines())
    w = _template_world(tmp_path, _GUIDELINES, _SCENARIO, extra="  voice:\n" + voice)
    p = build_prompts(w, "task1_scenario1", resolve_settings(w))
    assert "You are playing the role of a cook in your own kitchen." in p.user_system
    (w.path("prompts") / "voice/world/user").mkdir(parents=True, exist_ok=True)
    (w.path("prompts") / "voice/world/user/world_guidelines.md").write_text(_GUIDELINES)
    (w.path("prompts") / "voice/world/agent").mkdir(parents=True, exist_ok=True)
    (w.path("prompts") / "voice/world/agent/world_policy.md").write_text(
        (w.path("prompts") / "audio_visual/world/agent/world_policy.md").read_text())
    for f in ("agent/system_prompt.md", "user/system_prompt.md"):
        pass  # the harness's voice prompts exist
    pv = build_prompts(w, "task1_scenario1", resolve_settings(w, ["audio_visual=false"]))
    assert "You are playing the role of a baker in your own kitchen." in pv.user_system


def test_user_prompt_without_the_calls_mode_is_refused(tmp_path):
    w = _template_world(tmp_path, _GUIDELINES, _SCENARIO)
    (w.path("prompts") / "voice/world/user").mkdir(parents=True, exist_ok=True)
    (w.path("prompts") / "voice/world/user/world_guidelines.md").write_text(_GUIDELINES)
    (w.path("prompts") / "voice/world/agent").mkdir(parents=True, exist_ok=True)
    (w.path("prompts") / "voice/world/agent/world_policy.md").write_text("# World Policy: Kitchen\n")
    with pytest.raises(WorldError, match="one section per mode"):
        build_prompts(w, "task1_scenario1", resolve_settings(w, ["audio_visual=false"]))


@pytest.mark.parametrize("guidelines, scenario, error", [
    (_GUIDELINES.replace("{{notes}}", "{{hints}}"), _SCENARIO, "blanks without a scenario field: \\['hints'\\]"),
    (_GUIDELINES, _SCENARIO + "extra: x\n", "scenario fields without a blank: \\['extra'\\]"),
    (_GUIDELINES.replace("{{role}}.", "{{facts}}."), _SCENARIO.replace("role: a cook in your own kitchen\n", ""),
     "holds a list, so it needs a line of its own"),
    (_GUIDELINES, _SCENARIO.replace("    times: once\n", ""), "needs exactly when, do and times"),
    (_GUIDELINES, "- just a list\n", "must be a mapping"),
])
def test_user_prompt_errors_name_the_problem(tmp_path, guidelines, scenario, error):
    w = _template_world(tmp_path, guidelines, scenario)
    with pytest.raises(WorldError, match=error):
        build_prompts(w, "task1_scenario1", resolve_settings(w))


def test_user_prompt_with_a_scenario_file_and_blanks_in_the_policy_are_refused(tmp_path):
    w = _template_world(tmp_path, _GUIDELINES, _SCENARIO)
    folder = w.path("prompts") / "audio_visual/scenarios/task1_scenario1"
    md = folder / "scenario.md"
    md.write_text((EXAMPLE / "prompts/audio_visual/scenarios/task1_scenario1/scenario.md").read_text())
    with pytest.raises(WorldError, match="both user_prompt values and a scenario.md"):
        build_prompts(w, "task1_scenario1", resolve_settings(w))
    md.unlink()
    (folder / "scenario.yaml").write_text(_SCENARIO)
    with pytest.raises(WorldError, match="go in config/scenarios/task1_scenario1.yaml under user_prompt"):
        build_prompts(w, "task1_scenario1", resolve_settings(w))
    (folder / "scenario.yaml").unlink()
    pol = w.path("prompts") / "audio_visual/world/agent/world_policy.md"
    pol.write_text(pol.read_text() + "\n{{role}}\n")
    with pytest.raises(WorldError, match="the world policy holds"):
        build_prompts(w, "task1_scenario1", resolve_settings(w))


def test_a_scenario_needs_no_prompt_folder_with_user_prompt(tmp_path):
    w = _template_world(tmp_path, _GUIDELINES, _SCENARIO)
    shutil.rmtree(w.path("prompts") / "audio_visual/scenarios/task1_scenario1")
    p = build_prompts(w, "task1_scenario1", resolve_settings(w))
    assert "You are playing the role of a cook in your own kitchen." in p.user_system


@pytest.mark.parametrize("src, want", [
    ("a\n<!-- c -->\nb", "a\nb"),                        # alone on its line: the line goes
    ("a\n  <!-- c -->\nb", "a\nb"),
    ("a\n<!-- two\nlines -->\nb", "a\nb"),
    ("- a <!-- optional -->\n- b", "- a\n- b"),          # ending a line: the line break stays
    ("a <!-- c -->", "a"),
    ("x <!-- c --> y", "x y"),                           # inside a line: a space stays
    ("<!-- c --> text\nb", "text\nb"),                   # opening a line: its indent stays
    ("  <!-- c --> text", "  text"),
    ("a\n<!-- x --> <!-- y -->\nb", "a\nb"),            # a run of notes is one
    ("x<!-- c -->y", "xy"),                              # no space where there was none
    ("- a <!-- c -->\r\n- b", "- a\r\n- b"),             # Windows line ends
    ("a\r\n<!-- c -->\r\nb", "a\r\nb"),
])
def test_strip_comments_keeps_lines_whole(src, want):
    from tau2.worlds.scenario import strip_comments
    assert strip_comments(src) == want


@pytest.mark.parametrize("line, refused", [
    ("Say it once -- then stop.", True),         # a spaced double hyphen, punctuation the house rule bans
    ("Say it once --\nthen stop.", True),
    ("Say it once \u2014 then stop.", True),     # em dash
    ("Run ls --all to list them.", False),       # a CLI flag stays allowed
])
def test_a_spaced_double_hyphen_is_refused_like_a_dash(tmp_path, line, refused):
    copy = tmp_path / "dw"
    shutil.copytree(EXAMPLE, copy)
    policy = copy / "prompts/audio_visual/world/agent/world_policy.md"
    policy.write_text(policy.read_text() + "\n" + line + "\n")
    w = load_world(copy)
    if refused:
        with pytest.raises(WorldError, match="spaced double hyphen"):
            build_prompts(w, "task1_scenario1", resolve_settings(w))
    else:
        assert line in build_prompts(w, "task1_scenario1", resolve_settings(w)).agent_system


def test_tools_files_in_the_old_format_name_still_load(tmp_path):
    """The format is duplexworld-tools/1 files that say tau2-av-tools/1 still load."""
    import json
    from tau2.worlds import tools as T
    assert T.FORMAT == "duplexworld-tools/1" and "tau2-av-tools/1" in T.LEGACY_FORMATS


def test_label_values_join_the_label(tmp_path):
    """world.label_values names settings that are not true or false (ComputerUseWorld's cues); a value
 other than the default joins the label as <name>_<value>, and settings_from_label reads it back."""
    from tau2.demo.record import settings_from_label

    copy = tmp_path / "w"
    shutil.copytree(EXAMPLE, copy)
    cfg = (copy / "config/world.yaml").read_text().replace("  entry: user:run\n", "  entry: user:run\n  label_values: [cues]\n")
    cfg = cfg.replace("  zoom: false\n", "  zoom: false\n  cues: declared\n")
    (copy / "config/world.yaml").write_text(cfg)
    w = load_world(copy)
    assert settings_label(w, resolve_settings(w)) == "video"
    assert settings_label(w, resolve_settings(w, ["cues=none"])) == "video_cues_none"
    assert settings_label(w, resolve_settings(w, ["cues=none", "audio_visual=false"])) == "voice_cues_none"
    odd = settings_label(w, resolve_settings(w, ["cues=a_b+c"]))
    assert odd.startswith("video_cues_") and len(odd) == len("video_cues_") + 6
    got = settings_from_label("video_zoom_cues_none", ["audio_visual", "video", "zoom"], values=["cues"])
    assert got == {"audio_visual": True, "video": True, "zoom": True, "cues": "none"}
    assert settings_from_label("video_zoom", ["audio_visual", "video", "zoom"], values=["cues"])["zoom"] is True


def test_an_empty_list_value_drops_its_line_and_label():
    """a list may be empty only when the caller allows it; the rendered text then has neither the list
 nor its label."""
    from tau2.worlds.scenario import check_scenario_values, fill_blanks

    vals = {"notes": ["a note"], "items": []}
    with pytest.raises(ValueError):
        check_scenario_values(vals)
    assert check_scenario_values(vals, empty_ok=("items",)) == vals
    tpl = "## Notes\n{{notes}}\n\nItems:\n{{items}}"
    assert fill_blanks(tpl, vals) == "## Notes\n- a note"
    assert fill_blanks(tpl, dict(vals, items=["one"])) == "## Notes\n- a note\n\nItems:\n- one"
