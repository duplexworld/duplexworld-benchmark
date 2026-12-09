# tests of the generated docs/TOOLS.md and data/apps/op_table.json
import importlib.util
import json
import os
import subprocess
import sys

import yaml

from computeruseworld.scenario.schema import style_problems


def _script(world_root, name):
    spec = importlib.util.spec_from_file_location(name, world_root / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_tools_md_compiles_tools_notes_and_counts(world_root, mini_world):
    notes = mini_world / "tools" / "apps" / "calc" / "notes.yaml"
    notes.write_text(yaml.safe_dump({
        "modelled_on": "OSWorld-MCP's Calc tools and excel-mcp-server",
        "tools": {"calc_write_range": "excel-mcp-server write_data_to_excel", "calc_nope": "x"}}))
    (mini_world / "data" / "apps").mkdir(parents=True)
    (mini_world / "data" / "apps" / "coverage_calc.json").write_text(json.dumps({"osworld_tasks": 47, "solved": 30}))
    text, warn = _script(world_root, "make_tools_md").render(mini_world)
    assert style_problems(text) == []
    assert "**One line to say out loud:**" in text
    for app in ("calc", "writer", "impress", "thunderbird", "chrome", "vscode", "os", "code", "shotcut", "audacity", "gimp",
                "vlc", "handbrake"):
        assert f"## `{app}`: " in text
    assert "| `calc_write_range` | Fixture: write a block of values or formulas into one sheet, starting at one cell. |" \
           " `document`, `sheet`, `top_left`, `tsv` | yes | not stated | 0 / 2 | excel-mcp-server write_data_to_excel |" in text
    assert "| `thunderbird_send_message` |" in text and "`attachments` (optional)" in text
    assert "Modelled on: OSWorld-MCP's Calc tools and excel-mcp-server" in text
    assert "Modelled on (survey, E2, until the owner's notes): Chrome DevTools MCP" in text
    assert "30 of 47 OSWorld calc tasks solved by a tool-call oracle (64%)" in text
    (mini_world / "data" / "apps" / "coverage_calc.json").write_text(json.dumps(
        {"summary": {"tasks": 40, "solvable_by_oracle": 30, "live_passed": 9, "live_failed": 1}}))
    text, _ = _script(world_root, "make_tools_md").render(mini_world)
    assert "30 of 40 OSWorld calc tasks have a tool-call oracle (75%); 9 of 10 replayed live pass" in text
    assert "| `pro_multi_1` | probe | calc, thunderbird | 16 | 4 / 5 | focus_window, open_file, explore_files, cancel_pending, zoom | " \
           "all present |" in text
    assert "11 app tools across 2 of 13 apps" in text
    assert any("calc_nope" in w for w in warn)


def test_tools_md_labels_sources_front_and_uses(world_root, mini_world):
    """-6, -7: a benchmark other than OSWorld names itself, our own ideas say so, the front map and the
 per-tool uses are shown, and multi_apps coverage gets its own line."""
    apps = mini_world / "data" / "apps"
    apps.mkdir(parents=True)
    (apps / "coverage_calc.json").write_text(json.dumps({
        "source": "DeskCraft (arXiv 2606.03103), its Calc tasks; OSWorld has none",
        "summary": {"strict_first": "3 of 9 DeskCraft tasks pass every check live", "tasks": 9},
        "tool_use": {"calls": {"calc_write_range": 4}},
        "multi_apps_summary": {"tasks": 5, "solvable_by_oracle": 2, "vm_passed": 1, "scope": "the office family"}}))
    (apps / "coverage_thunderbird.json").write_text(json.dumps({
        "summary": {"ideas": 8, "solvable": 6},
        "tasks": [{"oracle": [{"tool": "thunderbird_reply", "args": {}}, {"tool": "thunderbird_reply", "args": {}}]}]}))
    (mini_world / "tools" / "apps" / "calc" / "notes.yaml").write_text(yaml.safe_dump({
        "modelled_on": "x", "front": {"plain": "never: UNO only.", "calc_save": "sometimes: a Keep format question"}}))
    text, warn = _script(world_root, "make_tools_md").render(mini_world)
    assert "3 of 9 DeskCraft tasks pass every check live (not OSWorld: DeskCraft)" in text
    assert "Source: DeskCraft (arXiv 2606.03103), its Calc tasks; OSWorld has none." in text
    assert "Also: OSWorld multi_apps tasks (the office family): 2 of 5 have a tool-call oracle, 1 pass" in text
    assert "own task ideas, not an external benchmark: 6 of 8 have a tool-call oracle (75%)" in text
    assert "Front: never: UNO only." in text
    assert "| `calc_save` |" in text and "| sometimes: a Keep format question | 0 / 1 |" in text
    assert "| no | not stated | 4 / 2 |" in text or "| yes | not stated | 4 / 2 |" in text   # calc_write_range
    assert "| `thunderbird_reply` |" in text and " | 2 / 0 | " in text
    assert "No coverage oracle uses" in text
    assert "## Limits a reader should know" in text and "No other reading tools" in text
    assert not [w for w in warn if "unknown keys" in w]


def test_tools_md_as_asked_outside_front_and_drafts(world_root, mini_world):
    """the as-asked count and the outside-benchmark line are shown, a tool whose
 own text says it comes to the front says so, the status column is only about tools files, and a draft that lands
 in config/scenarios does not move the page."""
    apps = mini_world / "data" / "apps"
    apps.mkdir(parents=True)
    (apps / "coverage_calc.json").write_text(json.dumps({"summary": {
        "tasks": 47, "solvable_by_oracle": 46, "yes_as_asked": 44, "yes_by_workaround": 2, "live_passed": 46,
        "live_failed": 0}}))
    (apps / "coverage_thunderbird.json").write_text(json.dumps({
        "summary": {"ideas": 8, "solvable": 6},
        "outside": {"source": "the app's own guide (https://example.test/guide)",
                    "summary": {"tasks": 22, "solvable": 12, "missing_families": ["crop"]}}}))
    f = mini_world / "tools" / "apps" / "calc" / "agent" / "tools.json"
    obj = json.loads(f.read_text())
    obj["tools"][0]["description"] += " The spreadsheet's window comes to the front."
    f.write_text(json.dumps(obj))
    mk = _script(world_root, "make_tools_md")
    text, _ = mk.render(mini_world)
    assert "46 of 47 OSWorld calc tasks have a tool-call oracle (98%), 44 done as the task asks and 2 by a " \
           "workaround" in text
    assert "Also: outside our own ideas, the app's own guide: 12 of 22 tasks have a tool-call oracle (55%), " \
           "as-asked not judged yet (workarounds count as solved); missing: crop." in text
    assert "| yes | always, its description says so | " in text
    assert "| scenario | kind | apps | tools | oracle calls | world tools | tools files |" in text
    draft = mini_world / "config" / "scenarios" / "pro_multi_4.yaml"
    draft.write_text((mini_world / "config" / "scenarios" / "pro_multi_1.yaml").read_text().replace(
        "id: pro_multi_1", "id: pro_multi_4"))
    assert mk.render(mini_world)[0] == text      # a draft in progress is not counted


def test_tools_md_on_disk_is_up_to_date(world_root):
    """TOOLS.md is the project's D0 page; a tools, notes or coverage change without a regeneration fails
 here, not in a review. Fix: run scripts/make_tools_md.py."""
    text, _ = _script(world_root, "make_tools_md").render(world_root)
    on_disk = (world_root / "docs" / "TOOLS.md").read_text(encoding="utf-8")
    assert on_disk == text, "docs/TOOLS.md is stale: run scripts/make_tools_md.py"


def test_op_table_on_disk_is_up_to_date(world_root):
    """request: a stale op table fails here, not at a call's P2. Fix: run scripts/export_op_table.py."""
    env = dict(os.environ, LOGURU_LEVEL="ERROR")
    p = subprocess.run([sys.executable, "-s", str(world_root / "scripts" / "export_op_table.py"), "--check"],
                       capture_output=True, text=True, env=env, timeout=120)
    assert p.returncode == 0, (p.stdout + p.stderr)[-2000:]


def test_tools_md_on_the_real_world_is_clean(world_root):
    text, warn = _script(world_root, "make_tools_md").render(world_root)
    assert style_problems(text) == [] and not [w for w in warn if "house style" in w]
    assert "| `focus_window` |" in text and "| `zoom` |" in text and "| `open_file` |" in text
    assert "OSWorld audacity" not in text and "(not OSWorld: DeskCraft" in text   # 


def test_op_table_export(world_root, tmp_path):
    out = tmp_path / "op_table.json"
    env = dict(os.environ, LOGURU_LEVEL="ERROR")
    p = subprocess.run([sys.executable, "-s", str(world_root / "scripts" / "export_op_table.py"), "--out", str(out)],
                       capture_output=True, text=True, env=env, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    t = json.loads(out.read_text())
    assert t["format"] == "cuw-op-table/1" and len(t["table_sha256"]) == 64
    names = {o["name"] for o in t["ops"]}
    assert {"core.ping", "core.job", "desktop.focus_window", "desktop.locate", "desktop.snapshot"} <= names
    assert t["tools"]["focus_window"] == {"file": "tools/shared/agent/tools.json", "app": "world",
                                          "op": "desktop.focus_window", "runs_on": "vm", "class": "view",
                                          "background": True, "args": ["window"]}
    assert t["tools"]["zoom"]["runs_on"] == "host" and t["tools"]["cancel_pending"]["op"] is None
    assert set(t["apps"]) == {"calc", "writer", "impress", "thunderbird", "chrome", "vscode", "os", "code", "shotcut",
                              "audacity", "gimp", "vlc", "handbrake"}
    assert t["vm"]["package"] == "cuw_app_ops" and "busy" in t["error_codes"]
    p2 = subprocess.run([sys.executable, "-s", str(world_root / "scripts" / "export_op_table.py"), "--out", str(out),
                         "--check"], capture_output=True, text=True, env=env, timeout=120)
    assert p2.returncode == 0 and "up to date" in p2.stdout
