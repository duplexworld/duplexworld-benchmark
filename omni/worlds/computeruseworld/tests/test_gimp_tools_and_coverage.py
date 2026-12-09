# the gimp tools file agrees with the VM ops and the style lint; coverage_gimp.json is consistent
"""tools/apps/gimp/agent/tools.json against the op table, lint and notes.yaml; data/apps/coverage_gimp.json:
every oracle calls gimp tools with arguments their schema accepts, and the summary counts its rows."""
import media_tools_kit as kit

from computeruseworld.vm.app_ops import core


def test_tools_map_to_ops():
    kit.check_tools_map_to_ops("gimp", core.op_table())


def test_style_lint_and_house_style():
    kit.check_style("gimp")


def test_notes_yaml_names_every_tool():
    kit.check_notes("gimp")


def test_coverage_oracles_and_summary():
    cov, solvable = kit.check_oracles("gimp")
    s = cov["summary"]
    rows = cov["tasks"]
    if "solvable_by_oracle" in s:
        assert s["solvable_by_oracle"] == len(solvable)
    assert s.get("tasks", len(rows)) == len(rows)


def test_gimp_enums_are_the_modules_lists():
    from computeruseworld.vm.app_ops import gimp as g
    by = {t["name"]: t for t in kit.tools("gimp")}
    assert by["gimp_edit_layer"]["parameters"]["properties"]["action"]["enum"] == list(g.LAYER_ACTIONS)


def test_gimp_live_runs_passed_osworlds_checker():
    cov = kit.coverage("gimp")
    for row in cov["tasks"]:
        if "verified" in row and row["status"] == "solvable":
            assert row["verified"]["score"] == 1.0, row["id"]


def test_postconfig_exports_and_the_checker_blind_task():
    """every export that stands for OSWorld's post-config is marked and not counted as a use; e2dd0213 moves
 the text by x only (its y offset is not on screen). b148e375 is done on screen, counted apart."""
    cov = kit.coverage("gimp")
    by = {r["id"][:8]: r for r in cov["tasks"]}
    for r in cov["tasks"]:
        for st in r["oracle"]:
            if st["tool"] == "gimp_export_image" and r["status"] == "solvable":
                assert st.get("harness_postconfig") is (False if r["id"].startswith("77b8ab4d") else True) or \
                    (r["id"].startswith("77b8ab4d") and "harness_postconfig" not in st), r["id"]
    assert by["e2dd0213"]["oracle"][0]["args"] == {"action": "move", "layer": "Thanks World", "x": 40}
    b = by["b148e375"]
    assert b["status"] == "checker_blind" and b["oracle"][0]["args"] == {"action": "new", "layer": "Square"}
    assert "Square" in b["verified"]["on_screen"]["layers"]
    assert cov["summary"]["checker_blind"] == 1 and cov["summary"]["solvable_by_oracle"] == 10
    assert cov["tool_uses"]["gimp_export_image"]["osworld"] == 1  # 77b8ab4d, whose export is the task itself


def test_every_tool_has_a_measured_use():
    kit.check_tool_uses("gimp")
