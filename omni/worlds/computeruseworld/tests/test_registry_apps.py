# tests of the app registry (config/apps.yaml, world.yaml) and a scenario's agent tool set
import json
import shutil

import pytest
import yaml

from computeruseworld.apps import registry as reg
from computeruseworld.scenario import schema as S
from tau2.worlds import load_tools, load_world, resolve_settings


def _tool(name, bg=True, desc="Do one thing to the app."):
    if bg:
        desc += (" This runs in the background: the call only queues the change, and the change is done only when a "
                 "result for this call arrives with status completed.")
    return {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": {"x": {"type": "string", "description": "A value."}},
                           "required": ["x"]},
            "background": bg, "returns_image": False}


def _write_tools(root, app, names):
    f = root / "tools" / "apps" / app / "agent" / "tools.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"format": "duplexworld-tools/1", "tools": [_tool(n) for n in names]}, indent=1))
    return f


# == config/apps.yaml and world.yaml
def test_twelve_apps_in_three_families(world_root):
    apps = reg.load_apps(world_root)
    assert list(apps) == list(reg.APP_IDS)
    fams = {f: sorted(a for a, v in apps.items() if f in v.families()) for f in reg.FAMILIES}
    assert fams == {"professional": ["calc", "chrome", "impress", "thunderbird", "writer"],
                    "ide": ["chrome", "code", "os", "vscode"],   # chrome also_in ide, code added
                    "studio": ["audacity", "gimp", "handbrake", "shotcut", "vlc"]}
    for a in apps.values():
        assert a.tools == f"tools/apps/{a.id}/agent/tools.json"
        assert set(a.launch) == {w.name for w in a.windows}
    assert {w.name for w in apps["os"].windows} == {"terminal", "files", "settings"}
    assert all(a.version for a in apps.values()) and "exec /usr/local/bin/cuw-gimp" in apps["gimp"].launch["gimp"]   # after the gimprc title line


def test_app_wm_classes_match_what_b09_measured(world_root):
    # docs/VM.md section 5: column 3 of wmctrl -lx on cuw; core.match_windows must find each app by its name
    from computeruseworld.vm.app_ops import core

    measured = {"calc": "libreoffice.libreoffice-calc", "writer": "libreoffice.libreoffice-writer",
                "impress": "libreoffice.libreoffice-impress", "chrome": "google-chrome.Google-chrome",
                "thunderbird": "Mail.thunderbird", "vscode": "code.Code", "os": "gnome-terminal-server.Gnome-terminal",
                "shotcut": "shotcut.Shotcut", "audacity": "audacity.Audacity", "gimp": "gimp.Gimp", "vlc": "vlc.vlc",
                "handbrake": "ghb.Ghb"}
    apps = reg.load_apps(world_root)
    wins = [{"id": i, "title": f"window {i}", "wm_class": c} for i, c in enumerate(measured.values())]
    for app_id, cls in measured.items():
        alias = apps[app_id].windows[0].aliases[0]
        found = core.match_windows(wins, alias, reg.window_aliases([app_id], world_root))
        assert [w["wm_class"] for w in found] == [cls], app_id


def test_world_yaml_loads_in_the_harness(world_root):
    w = load_world(world_root)
    assert (w.name, w.runtime) == ("computeruseworld", "desktop_vm")
    # spell_names: a diagnostic call condition, off by default (prompt generation 2)
    assert w.settings == {"audio_visual": True, "video": True, "zoom": False, "screen_text": False, "spell_names": False,
                          "full_duplex_user": True, "cues": "declared"}
    cfg = reg.load_world_config(world_root)
    assert list(cfg["cells"]) == list(S.CELLS)
    assert [v["number"] for v in cfg["cells"].values()] == [S.scenario_number(c) for c in S.CELLS]
    sc = cfg["defaults"]["scenario"]
    assert (sc["per_cell"], sc["world_min_rows"], sc["world_max_row_uses"]) == (S.PER_CELL, 6, 3)
    assert cfg["world"]["policy_blanks"] == "prompts.compose:policy_blanks"
    assert reg.tool_limits(world_root) == {"per_app": (5, 9), "per_app_max": {"calc": 11, "gimp": 10, "audacity": 10, "shotcut": 10}, "warn_above": 20,
                                           "refuse_above": None}  # no hard limit for now


def test_apps_yaml_refuses_a_bad_entry(mini_world):
    f = mini_world / "config" / "apps.yaml"
    doc = yaml.safe_load(f.read_text())
    doc["apps"]["vlc"]["family"] = "professional"
    f.write_text(yaml.safe_dump(doc))
    with pytest.raises(reg.RegistryError, match="disagree"):
        reg.load_apps(mini_world)
    doc["apps"]["vlc"]["family"] = "studio"
    doc["apps"]["vlc"]["extra"] = 1
    f.write_text(yaml.safe_dump(doc))
    with pytest.raises(reg.RegistryError, match="keys must be"):
        reg.load_apps(mini_world)
    del doc["apps"]["vlc"]
    f.write_text(yaml.safe_dump(doc))
    with pytest.raises(reg.RegistryError, match="missing"):
        reg.load_apps(mini_world)


def test_window_aliases_are_unique_and_point_at_a_match(world_root):
    al = reg.window_aliases(root=world_root)
    assert {"Calc", "Thunderbird", "Terminal", "Files", "Shotcut", "GIMP", "VLC"} <= set(al)
    assert all(v["title_match"] or v["wm_class"] for v in al.values())
    assert set(reg.window_aliases(["calc"], world_root)) == {"Calc", "LibreOffice Calc"}


# == world tools
def test_world_tools_match_the_harness_and_gate_zoom(world_root):
    tools, sources, warnings = reg.world_tools(None, world_root)
    assert [t["name"] for t in tools] == ["focus_window", "open_file", "explore_files", "cancel_pending"]  # zoom is off by default
    assert warnings == []
    tools_on, _, _ = reg.world_tools({**reg.default_settings(world_root), "zoom": True}, world_root)
    assert [t["name"] for t in tools_on] == ["focus_window", "open_file", "explore_files", "cancel_pending", "zoom"]
    assert reg.max_settings(world_root)["zoom"] is True
    w = load_world(world_root)
    harness = load_tools(w, resolve_settings(w, ["zoom=true"]))
    assert harness.agent == tools_on  # the harness loads the same world tools, in the same order


def test_world_tool_texts(world_root):
    tools, _, _ = reg.world_tools(reg.max_settings(world_root), world_root)
    by = {t["name"]: t for t in tools}
    assert by["focus_window"]["background"] is True and "in the background" in by["focus_window"]["description"]
    assert by["cancel_pending"]["background"] is False and by["zoom"]["returns_image"] is True
    assert "screen:x0,y0,x1,y1" in by["zoom"]["parameters"]["properties"]["target"]["description"]


# == composing a scenario's tool set
def test_compose_world_tools_then_each_app(mini_world):
    ts = reg.compose_toolset(["calc", "thunderbird"], reg.max_settings(mini_world), mini_world)
    assert ts.names[:5] == ["focus_window", "open_file", "explore_files", "cancel_pending", "zoom"]
    assert ts.names[5:11] == ["calc_write_range", "calc_sort_range", "calc_format_range", "calc_manage_sheet",
                             "calc_insert_chart", "calc_save"]
    assert ts.count == 16 and ts.complete and ts.warnings == []
    assert ts.sources["tools/apps/calc/agent/tools.json"][0] == "calc_write_range"
    scen = reg.scenario_toolset({"apps": ["thunderbird"]}, None, mini_world)
    assert scen.count == 3 + 5   # no office app: no open_file


def test_compose_refuses_mixed_families_and_unknown_apps(mini_world):
    with pytest.raises(reg.RegistryError, match="mix the families"):
        reg.compose_toolset(["calc", "vscode"], None, mini_world, allow_missing=True)
    with pytest.raises(reg.RegistryError, match="unknown apps"):
        reg.compose_toolset(["excel"], None, mini_world)
    with pytest.raises(reg.RegistryError, match="named twice"):
        reg.compose_toolset(["calc", "calc"], None, mini_world)


def test_missing_tools_file_is_refused_or_listed(mini_world):
    with pytest.raises(reg.RegistryError, match="no tools file yet"):
        reg.compose_toolset(["calc", "chrome"], None, mini_world)
    ts = reg.compose_toolset(["calc", "chrome"], None, mini_world, allow_missing=True)
    assert ts.missing == ["chrome"] and not ts.complete
    assert any("count is incomplete" in w for w in ts.warnings)


def test_a_name_given_twice_is_refused(mini_world):
    _write_tools(mini_world, "writer", ["writer_a", "writer_b", "writer_c", "writer_d", "writer_a"])
    with pytest.raises(reg.RegistryError, match="tools named twice"):
        reg.compose_toolset(["writer"], None, mini_world)


def _set_refuse_above(root, value):
    f = root / "config" / "world.yaml"
    doc = yaml.safe_load(f.read_text())
    doc["defaults"]["tools"]["scenario_refuse_above"] = value
    f.write_text(yaml.safe_dump(doc, sort_keys=False))


def test_no_limit_when_world_yaml_says_null(mini_world):
    _write_tools(mini_world, "calc", [f"calc_t{i}" for i in range(10)])
    _write_tools(mini_world, "writer", [f"writer_t{i}" for i in range(8)])
    _write_tools(mini_world, "impress", [f"impress_t{i}" for i in range(8)])
    _set_refuse_above(mini_world, None)
    ts = reg.compose_toolset(["calc", "writer", "impress"], None, mini_world)
    assert ts.count > 24 and any("above the aim of 20" in w for w in ts.warnings)


def test_counts_warn_above_20_and_refuse_above_24(mini_world):
    _write_tools(mini_world, "calc", [f"calc_t{i}" for i in range(10)])
    _write_tools(mini_world, "writer", [f"writer_t{i}" for i in range(8)])
    _write_tools(mini_world, "impress", [f"impress_t{i}" for i in range(8)])
    _set_refuse_above(mini_world, 24)   # the world has no hard limit now; the mechanism still works
    ts = reg.compose_toolset(["calc", "writer"], reg.max_settings(mini_world), mini_world)
    assert ts.count == 23 and any("above the aim of 20" in w for w in ts.warnings)
    with pytest.raises(reg.RegistryError, match="above 24: refused"):
        reg.compose_toolset(["calc", "writer", "impress"], None, mini_world)


def test_per_app_count_warnings(mini_world):
    _write_tools(mini_world, "calc", [f"calc_t{i}" for i in range(12)])
    _write_tools(mini_world, "writer", [f"writer_t{i}" for i in range(4)])
    ws = reg.compose_toolset(["calc"], None, mini_world).warnings
    assert ws == ["calc has 12 tools; the contract asks for 5 to 11"]
    ws = reg.compose_toolset(["writer"], None, mini_world).warnings
    assert ws == ["writer has 4 tools; the contract asks for 5 to 9"]


# == each tools file is checked
def test_the_harness_validator_runs_on_every_file(mini_world):
    f = _write_tools(mini_world, "writer", ["writer_a"] * 1)
    obj = json.loads(f.read_text())
    obj["tools"][0]["parameters"]["additionalProperties"] = False
    f.write_text(json.dumps(obj))
    with pytest.raises(reg.RegistryError, match="schema keywords not allowed"):
        reg.app_tools("writer", mini_world)
    obj["tools"][0] = {k: obj["tools"][0][k] for k in ("description", "name", "parameters", "background",
                                                       "returns_image")}
    f.write_text(json.dumps(obj))
    with pytest.raises(reg.RegistryError, match="exactly the keys"):
        reg.app_tools("writer", mini_world)
    f.write_text("{not json")
    with pytest.raises(reg.RegistryError, match="not valid JSON"):
        reg.app_tools("writer", mini_world)


def test_app_tools_are_named_after_their_app(mini_world):
    _write_tools(mini_world, "writer", ["write_text"])
    with pytest.raises(reg.RegistryError, match="must be named writer_<verb>"):
        reg.app_tools("writer", mini_world)


def test_tool_descriptions_follow_house_style(mini_world):
    f = _write_tools(mini_world, "writer", ["writer_a"])
    obj = json.loads(f.read_text())
    obj["tools"][0]["description"] = "Insert text " + chr(0x2014) + " then save."
    f.write_text(json.dumps(obj))
    with pytest.raises(reg.RegistryError, match="em dash"):
        reg.app_tools("writer", mini_world)
    obj["tools"][0]["description"] = "Insert text. This runs later."
    f.write_text(json.dumps(obj))
    _, warnings = reg.read_tools(f, mini_world, "writer")
    assert any("does not say it runs in the background" in w for w in warnings)


def test_world_tools_dir_is_copied_whole(world_root, tmp_path):
    # the world tools folders hold only the files the registry and the harness read
    names = sorted(p.relative_to(world_root).as_posix() for p in (world_root / "tools").glob("*/agent/tools.json"))
    assert names == ["tools/audio_visual/agent/tools.json", "tools/shared/agent/tools.json"]
    shutil.copytree(world_root / "tools" / "shared", tmp_path / "x")


# == tools to VM ops
def test_tool_op_mapping(world_root):
    assert reg.tool_op("calc_write_range", world_root) == "calc.write_range"
    assert reg.tool_op("os_run_command", world_root) == "os.run_command"
    assert reg.tool_op("focus_window", world_root) == "desktop.focus_window"
    assert reg.tool_op("zoom", world_root) is None and reg.tool_op("cancel_pending", world_root) is None
    with pytest.raises(reg.RegistryError):
        reg.tool_op("write_range", world_root)


def test_check_op_table_finds_mismatches(mini_world):
    table = {"ops": [
        {"name": "desktop.focus_window", "app": "desktop", "args": ["window"], "optional": ["aliases"],
         "internal": False},
        {"name": "calc.write_range", "app": "calc", "args": ["document", "sheet", "top_left"], "optional": [],
         "internal": False},
        {"name": "calc.locate", "app": "calc", "args": ["anchor"], "optional": [], "internal": True},
        {"name": "thunderbird.reply", "app": "thunderbird", "args": ["message", "body", "quote"], "optional": [],
         "internal": False},
    ]}
    probs = reg.check_op_table(table, mini_world)
    text = "\n".join(probs)
    assert "calc_write_range sends ['tsv'], which calc.write_range does not take" in text
    assert "tool calc_save has no VM op calc.save" in text
    assert "thunderbird.reply requires ['quote']" in text
    assert "calc: no calc.snapshot op" in text
    assert "thunderbird: no thunderbird.locate op" in text
    assert "focus_window" not in text


def test_open_file_goes_to_office_scenarios_with_another_app(world_root):
    """open_file: only where an office app shares the desk with another app; it is counted."""
    rules = reg.world_tool_rules(world_root)
    assert rules["open_file"] == {"apps_any": ("calc", "writer", "impress"), "min_apps": 2}
    assert "open_file" not in reg.compose_toolset(["calc"], None, world_root).names
    assert "open_file" not in reg.compose_toolset(["chrome", "thunderbird"], None, world_root).names
    ts = reg.compose_toolset(["calc", "thunderbird"], None, world_root)
    assert ts.names[:3] == ["focus_window", "open_file", "explore_files"]
    assert reg.tool_op("open_file", world_root) == "desktop.open_file"


def test_bridge_args_carry_the_launch_map_only_with_open_file(world_root):
    args = reg.bridge_args({"apps": ["calc", "thunderbird"]}, world_root)
    launch = args["open_file"]["launch"]
    assert set(launch) == {"xlsx", "xls", "ods"} and all("{path}" in v for v in launch.values())
    assert "Thunderbird" in args["focus_window"]["aliases"]
    assert "open_file" not in reg.bridge_args({"apps": ["calc"]}, world_root)
    assert "open_file" not in reg.bridge_args({"apps": ["vscode", "os"]}, world_root)


def test_world_tool_rules_refuse_unknown_keys(mini_world):
    w = mini_world / "config" / "world.yaml"
    doc = yaml.safe_load(w.read_text())
    doc["defaults"]["tools"]["world_tool_rules"]["open_file"]["only_on_tuesdays"] = True
    w.write_text(yaml.safe_dump(doc, sort_keys=False))
    with pytest.raises(reg.RegistryError, match="apps_any and min_apps only"):
        reg.world_tool_rules(mini_world)


def test_apps_yaml_versions_match_the_current_image(world_root):
    """the versions in apps.yaml are those of the image CURRENT names."""
    vm = __import__("pathlib").Path("var/vm")
    cur = vm / "CURRENT"
    if not cur.is_file():
        pytest.skip("no image folder on this machine")
    man = json.loads((vm / (cur.read_text().strip() + ".manifest.json")).read_text())["apps"]
    apps = reg.load_apps(world_root)
    assert man["shotcut"]["melt"].split()[-1] in apps["shotcut"].version   # the bundle names its melt version
    assert apps["audacity"].version in man["audacity"]["version"]
    assert apps["gimp"].version in man["gimp"]["version"]
    assert apps["handbrake"].version in man["handbrake_cli"]
    assert apps["calc"].version in man["libreoffice"]


def test_harness_hooks_resolve_and_snapshot_after_has_its_op(world_root):
    """every desktop hook in world.yaml names a callable of the world package (toolset, tool_args and
 end-of-call collector), and each app of snapshot_after has a <app>.snapshot read op in the op table."""
    from tau2.desktop.call import WORLD_HOOKS

    from conftest import DEFAULT_CALL

    cfg = reg.load_world_config(world_root)
    hooks = cfg["desktop"]["hooks"]
    assert set(hooks) == {"toolset", "tool_args", "collect", "scenario_view"} and set(WORLD_HOOKS) <= set(hooks)
    for name in hooks:
        assert callable(DEFAULT_CALL.world_hook(name)), name
    table = json.loads((world_root / cfg["desktop"]["app_ops"]["op_table"]).read_text())
    ops = {o["name"]: o for o in table["ops"]}
    for app in cfg["desktop"]["app_ops"]["snapshot_after"]:
        assert ops[f"{app}.snapshot"]["class"] == "read", app




def test_world_folder_size(world_root):
    """CONTRACT.md section 2: the world folder stays under 300 MB, media included. Call records under experiments/
 are the harness's output (runs the maintainers approved), measured apart; caches are not counted."""
    total = {"world": 0, "experiments": 0}
    for p in world_root.rglob("*"):
        if p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts:
            key = "experiments" if p.relative_to(world_root).parts[0] == "experiments" else "world"
            total[key] += p.stat().st_size
    assert total["world"] < 300 * 1024 * 1024, total


B01_FILES = ("README.md", "config/world.yaml", "config/apps.yaml", "docs/ARCHITECTURE.md", "docs/TOOLS.md",
             "tools/shared/agent/tools.json", "tools/audio_visual/agent/tools.json", "src/__init__.py",
             "src/apps/registry.py", "src/scenario/schema.py", "src/scenario/validate.py", "src/vm/app_ops/core.py",
             "scripts/validate_scenarios.py", "scripts/make_tools_md.py", "scripts/export_op_table.py",
             "tests/conftest.py")


def test_b01_files_follow_house_style(world_root):
    """No em or en dash, no double hyphen as punctuation (only a CLI flag), never the user simulator's name."""
    bad = {f: S.style_problems((world_root / f).read_text(encoding="utf-8")) for f in B01_FILES}
    assert not {f: p for f, p in bad.items() if p}, bad
