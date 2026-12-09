# the vlc tools file agrees with the VM ops and the style lint; coverage_vlc.json is consistent
"""tools/apps/vlc/agent/tools.json against the op table, lint and notes.yaml; data/apps/coverage_vlc.json:
every oracle calls vlc tools with arguments their schema accepts, and the summary counts its rows."""
import media_tools_kit as kit

from computeruseworld.vm.app_ops import core


def test_tools_map_to_ops():
    kit.check_tools_map_to_ops("vlc", core.op_table())


def test_style_lint_and_house_style():
    kit.check_style("vlc")


def test_notes_yaml_names_every_tool():
    kit.check_notes("vlc")


def test_coverage_oracles_and_summary():
    cov, solvable = kit.check_oracles("vlc")
    s = cov["summary"]
    rows = cov["tasks"]
    if "solvable_by_oracle" in s:
        assert s["solvable_by_oracle"] == len(solvable)
    assert s.get("tasks", len(rows)) == len(rows)


def test_vlc_enums_are_the_modules_lists():
    from computeruseworld.vm.app_ops import vlc as v
    by = {t["name"]: t for t in kit.tools("vlc")}
    assert by["vlc_convert"]["parameters"]["properties"]["transform"]["enum"] == list(v.TRANSFORMS)


def test_vlc_live_runs_passed_osworlds_checker():
    cov = kit.coverage("vlc")
    for row in cov["tasks"]:
        if "verified" in row:
            sim = set(row["checker"]) <= {"compare_images", "compare_audios"}
            assert row["verified"]["score"] == 1.0 or (sim and row["verified"]["score"] >= 0.9), row["id"]


def test_every_tool_has_a_measured_use():
    kit.check_tool_uses("vlc")
