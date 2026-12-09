# the audacity tools file agrees with the VM ops and the style lint; coverage_audacity.json is consistent
"""tools/apps/audacity/agent/tools.json against the op table, lint and notes.yaml; data/apps/coverage_audacity.json:
every oracle calls audacity tools with arguments their schema accepts, and the summary counts its rows."""
import media_tools_kit as kit

from computeruseworld.vm.app_ops import core


def test_tools_map_to_ops():
    kit.check_tools_map_to_ops("audacity", core.op_table())


def test_style_lint_and_house_style():
    kit.check_style("audacity")


def test_notes_yaml_names_every_tool():
    kit.check_notes("audacity")


def test_coverage_oracles_and_summary():
    cov, solvable = kit.check_oracles("audacity")
    s = cov["summary"]
    rows = cov["tasks"]
    if "solvable_by_oracle" in s:
        assert s["solvable_by_oracle"] == len(solvable)
    assert s.get("tasks", len(rows)) == len(rows)


def test_audacity_enums_are_the_modules_lists():
    from computeruseworld.vm.app_ops import audacity as aud
    by = {t["name"]: t for t in kit.tools("audacity")}
    p = lambda tool, arg: by[tool]["parameters"]["properties"][arg]  # noqa: E731
    assert p("audacity_edit_range", "action")["enum"] == list(aud.EDIT_ACTIONS)
    assert p("audacity_adjust_volume", "method")["enum"] == list(aud.VOLUME_METHODS)
    assert p("audacity_fade", "direction")["enum"] == list(aud.FADE_DIRECTIONS)
    rd = p("audacity_reduce_noise", "reduction_db")
    assert (rd["minimum"], rd["maximum"]) == aud.NR_DB_RANGE


def test_audacity_coverage_is_over_deskcraft_with_files_for_the_graph():
    cov = kit.coverage("audacity")
    assert "DeskCraft" in cov["source"] and len(cov["tasks"]) == 36
    for row in cov["tasks"]:
        assert row["files"]["reads"] is not None and row["files"]["checked"]
        for p in row["files"]["reads"] + row["files"]["writes"]:
            assert p.startswith("/home/user/")
        if "verified" in row:
            v = row["verified"]
            assert set(v) >= {"score", "scores", "audio_score", "ran", "env"}
            defects = set(row.get("checker_defects") or [])
            audio = [x["score"] for x in v["scores"] if x["audio"] and x["func"] not in defects]
            assert not audio or min(audio) == 1.0, row["id"]


def test_the_strict_number_comes_first_and_every_failing_check_is_explained():
    cov = kit.coverage("audacity")
    s = cov["summary"]
    assert list(s)[0] == "strict_first"
    strict = [r for r in cov["tasks"] if r["status"] == "solvable" and r.get("strict") == "pass"]
    assert s["live_passed_every_check_as_asked"] == len(strict)
    assert s["strict_first"].startswith("%d of %d " % (len(strict), len(cov["tasks"])))
    for r in cov["tasks"]:
        for f in r.get("failing_checks", []):
            assert f["class"] in ("project_format", "defective") and f["why"], (r["id"], f)
        if r["status"] == "partial":
            assert "split stereo" in r["instruction"].lower() or "split" in r["instruction"].lower(), r["id"]
    assert s["failing_checks_by_class"]["tools"] == 0
    split = [r for r in cov["tasks"] if "split stereo" in r["instruction"].lower()]
    assert split and all(r["status"] != "solvable" for r in split)  # the missing family is not counted solvable
