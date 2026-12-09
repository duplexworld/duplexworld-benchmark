# tests of the scenario validator: files and sha256, oracle tools and arguments, the six, drafts, the command line
import importlib.util
import json
import shutil

import pytest
import yaml

from computeruseworld.scenario import schema as S
from computeruseworld.scenario import validate as V

FIXTURE = "config/scenarios/pro_multi_1.yaml"


def _load(root):
    return yaml.safe_load((root / FIXTURE).read_text())


def _save(root, doc, name="pro_multi_1"):
    text =  yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
    (root / "config" / "scenarios" / f"{name}.yaml").write_text(text)


def _errs(rep):
    return [str(p) for p in rep.errors]


def test_the_fixture_validates_with_no_problem(mini_world):
    rep = V.validate_file(mini_world / FIXTURE, mini_world)
    assert rep.problems == []
    # 5 world tools (focus_window, open_file: an office app with another app, explore_files, cancel_pending, zoom) + 6 calc + 5 thunderbird
    assert rep.tool_count == 16 and rep.tools_complete
    assert rep.rows() == {"G1", "S1_useful", "S1_distractor", "I1"}


def test_sha256_and_missing_files(mini_world):
    doc = _load(mini_world)
    doc["start"]["files"][0]["sha256"] = "0" * 64
    _save(mini_world, doc)
    assert any("the file's sha256 is 7bb1f8c9" in e for e in _errs(V.validate_file(mini_world / FIXTURE, mini_world)))
    doc["start"]["files"][0]["src"] = "inputs/missing.xlsx"
    doc["start"]["mail"]["seed"] = "mail/none.json"
    _save(mini_world, doc)
    errs = _errs(V.validate_file(mini_world / FIXTURE, mini_world))
    assert any("missing.xlsx does not exist" in e for e in errs) and any("none.json does not exist" in e for e in errs)


def test_a_missing_unpinned_file_is_one_error(mini_world):
    doc = _load(mini_world)
    doc["start"]["files"].append({"src": "data/media/library/music/bed.wav", "dst": "/home/user/Music/bed.wav",
                                  "sha256": "pending_b07"})
    _save(mini_world, doc)
    errs = _errs(V.validate_file(mini_world / FIXTURE, mini_world))
    assert len(errs) == 1 and "bed.wav does not exist; pin its sha256 once it does" in errs[0]
    lib = mini_world / "data" / "media" / "library" / "music"
    lib.mkdir(parents=True)
    (lib / "bed.wav").write_bytes(b"RIFF")
    errs = _errs(V.validate_file(mini_world / FIXTURE, mini_world))
    assert len(errs) == 1 and "not pinned ('pending_b07'); the file's sha256 is " + V.sha256_of(lib / "bed.wav") in errs[0]


def test_mail_seed_pin(mini_world):
    doc = _load(mini_world)
    seed = mini_world / "data" / "scenarios" / "pro_multi_1" / "mail" / "seed.json"
    doc["start"]["mail"]["sha256"] = V.sha256_of(seed)
    _save(mini_world, doc)
    assert V.validate_file(mini_world / FIXTURE, mini_world).problems == []
    doc["start"]["mail"]["sha256"] = "0" * 64
    _save(mini_world, doc)
    assert any("the seed's sha256 is" in e for e in _errs(V.validate_file(mini_world / FIXTURE, mini_world)))


def test_library_sources_resolve_from_the_world_folder(mini_world):
    lib = mini_world / "data" / "media" / "library" / "music"
    lib.mkdir(parents=True)
    (lib / "bed.wav").write_bytes(b"RIFF")
    assert V.source_path(mini_world, "x", "data/media/library/music/bed.wav") == lib / "bed.wav"
    assert V.source_path(mini_world, "pro_multi_1", "inputs/a.xlsx") == (
        mini_world / "data" / "scenarios" / "pro_multi_1" / "inputs" / "a.xlsx")


def test_oracle_tools_must_exist_and_take_their_arguments(mini_world):
    doc = _load(mini_world)
    o = doc["stages"][0]["oracle"]
    o.append({"tool": "calc_fill_down", "args": {"range": "B2:B9"}})
    o.append({"tool": "calc_sort_range", "args": {"document": "orders.xlsx", "sheet": "Orders", "range": "A1:B9",
                                                  "key_column": "B", "order": "upwards", "has_header": True}})
    o.append({"tool": "calc_save", "args": {"document": 3}})
    o.append({"tool": "thunderbird_reply", "args": {"message": "x", "body": "y"}})  # another app of the scenario
    o.append({"tool": "focus_window", "args": {"window": "Calc"}})                   # a world tool is allowed
    o.append({"tool": "writer_save", "args": {}})                                    # not an app of the scenario
    _save(mini_world, doc)
    errs = "\n".join(_errs(V.validate_file(mini_world / FIXTURE, mini_world)))
    assert "'calc_fill_down' is not a tool of this scenario" in errs
    assert "unknown arguments ['has_header']" in errs
    assert "order must be one of ['ascending', 'descending'], got 'upwards'" in errs
    assert "document must be string, got int" in errs
    assert "'writer_save' is not a tool of this scenario: writer is not one of the scenario's apps" in errs
    assert "oracle[5]" not in errs and "oracle[6]" not in errs  # thunderbird_reply and focus_window are fine


def test_an_oracle_that_never_uses_its_stage_app_warns(mini_world):
    doc = _load(mini_world)
    doc["stages"][1]["oracle"] = [{"tool": "calc_save", "args": {"document": "orders.xlsx"}}]
    _save(mini_world, doc)
    rep = V.validate_file(mini_world / FIXTURE, mini_world)
    assert rep.ok and any("acts in thunderbird but its oracle calls none of thunderbird's tools" in str(w)
                          for w in rep.warnings)


def test_oracle_is_a_warning_while_the_app_has_no_tools(mini_world):
    (mini_world / "tools" / "apps" / "thunderbird" / "agent" / "tools.json").unlink()
    rep = V.validate_file(mini_world / FIXTURE, mini_world)
    warns = [str(p) for p in rep.warnings]
    assert any("not checked, thunderbird has no tools file yet" in w for w in warns)
    assert not rep.tools_complete and rep.tool_count == 11
    assert rep.ok  # a missing tools file does not fail the scenario in loop 1; the pop-up trigger is a warning only


def test_user_text_never_names_a_tool(mini_world):
    doc = _load(mini_world)
    doc["user_prompt"]["audio_visual"]["notes"] = ["If it helps, the agent can use calc_sort_range."]
    _save(mini_world, doc)
    assert any("names the tool 'calc_sort_range'" in e for e in _errs(V.validate_file(mini_world / FIXTURE,
                                                                                         mini_world)))


def test_popup_trigger_names_a_tool_of_the_scenario(mini_world):
    doc = _load(mini_world)
    doc["popups"][0]["trigger"] = {"after_tool_completed": "calc_fill_down"}
    _save(mini_world, doc)
    assert any("'calc_fill_down' is not one of the scenario's tools" in e
               for e in _errs(V.validate_file(mini_world / FIXTURE, mini_world)))


def test_header_and_house_style_on_the_raw_file(mini_world):
    text = (mini_world / FIXTURE).read_text()
    text = text.replace("Weekly orders", "Weekly orders " + "-" * 2 + " urgent")
    name = S.PERSONA_NAMES[2]
    text = text.replace("an office manager", f"{name}, an office manager")
    (mini_world / FIXTURE).write_text(text)
    errs = "\n".join(_errs(V.validate_file(mini_world / FIXTURE, mini_world)))
    assert "double hyphen used as punctuation" in errs
    assert f"names the user simulator ({name})" in errs


def test_user_guidelines_blanks_are_filled(mini_world):
    g = mini_world / "prompts" / "audio_visual" / "world" / "user" / "world_guidelines.md"
    g.parent.mkdir(parents=True)
    g.write_text("You are playing the role of {{role}}.\n\n{{goal}}\n\n{{facts}}\n\n{{notes}}\n\n"
                 "{{perceptual_additions}}\n\nWhen {{stop}}, end the call.\n")
    assert V.validate_file(mini_world / FIXTURE, mini_world).problems == []
    g.write_text(g.read_text() + "\n{{distractors}}\n")
    errs = _errs(V.validate_file(mini_world / FIXTURE, mini_world))
    assert any("does not fill the world guidelines" in e and "distractors" in e for e in errs)


def test_tool_set_refused_above_24(mini_world):
    _with_world_key(mini_world, "scenario_refuse_above", 24)   # the world has no hard limit now
    for app in ("calc", "thunderbird"):
        f = mini_world / "tools" / "apps" / app / "agent" / "tools.json"
        obj = json.loads(f.read_text())
        base = obj["tools"][0]
        obj["tools"] = [dict(base, name=f"{app}_t{i}") for i in range(11)]
        f.write_text(json.dumps(obj))
    rep = V.validate_file(mini_world / FIXTURE, mini_world)
    assert any("tool set refused" in e and "above 24" in e for e in _errs(rep))


def _six(root, mutate=None):
    """The fixture as the scenario of every cell (the rows stay the fixture's: G1, S1 twice, I1)."""
    for i, cell in enumerate(S.CELLS, 1):
        if cell == "pro_multi":
            continue
        doc = _load(root)
        doc["id"], doc["scenario"] = f"{cell}_1", i
        if mutate:
            mutate(doc, cell)
        _save(root, doc, f"{cell}_1")


def test_world_rules_across_the_six(mini_world):
    _six(mini_world)
    res = V.validate_world(mini_world)
    text = "\n".join(str(p) for p in res.world_problems)
    assert "row G1 is scored by 6 of the probe's rubrics" in text and "more than 3" in text
    assert "the six scenarios use 4 of the nine rows (G1 6, I1 6, S1_distractor 6, S1_useful 6); at least 6" in text
    assert "cells have their scenario" not in text  # all six cells are there


def test_a_row_with_its_own_cap(mini_world):
    """CONTRACT.md section 7: the S1 distractor may appear in every scenario (world.yaml
 defaults.scenario.world_row_caps); a row above its own cap is still an error."""
    _six(mini_world)
    res = V.validate_world(mini_world)
    assert not any(p.message.startswith("row S1_distractor") for p in res.world_problems if p.level == "error")
    assert any("S1_distractor 6" in p.message for p in res.world_problems)   # counted, within its cap
    w = mini_world / "config" / "world.yaml"
    doc = yaml.safe_load(w.read_text())
    doc["defaults"]["scenario"]["world_row_caps"] = {"S1_distractor": 5}
    w.write_text(yaml.safe_dump(doc, sort_keys=False))
    errs = [str(p) for p in V.validate_world(mini_world).world_problems if p.level == "error"]
    assert any("row S1_distractor is scored by 6 of the probe's rubrics" in e and "more than 5" in e for e in errs)


def test_the_extras_are_numbered_counted_and_never_capped(mini_world):
    """The lead's loop 3 extras (world.yaml defaults.scenario.extras): an extra is accepted with its own number,
 is not a second scenario of its cell, and its rows are shown beside the probe's, never capped."""
    _six(mini_world)
    for sid in ("pro_multi_2", "pro_multi_3"):
        doc = _load(mini_world)
        doc["id"], doc["scenario"] = sid, {"pro_multi_2": 7, "pro_multi_3": 8}[sid]
        _save(mini_world, doc, sid)
        shutil.copytree(mini_world / "data" / "scenarios" / "pro_multi_1", mini_world / "data" / "scenarios" / sid)
    res = V.validate_world(mini_world)
    extras = [r for r in res.reports if r.id in ("pro_multi_2", "pro_multi_3")]
    assert [r.id for r in extras] == ["pro_multi_2", "pro_multi_3"] and all(r.ok for r in extras), [
        [str(p) for p in r.errors] for r in extras]
    text = "\n".join(str(p) for p in res.world_problems)
    assert "cell pro_multi" not in text and "G1 6+2" in text and "S1_distractor 6+2" in text
    assert "row G1 is scored by 6 of the probe's rubrics" in text     # the probe's own count is unchanged
    doc = _load(mini_world)
    doc["id"], doc["scenario"] = "pro_multi_4", 13
    _save(mini_world, doc, "pro_multi_4")
    res = V.validate_world(mini_world)
    rep = next(r for r in res.reports if r.id == "pro_multi_4")
    assert any("one scenario per cell" in e and "pro_multi_2" in e for e in _errs(rep))


def test_a_rubric_counts_once_per_row(mini_world):
    rep = V.validate_file(mini_world / FIXTURE, mini_world)
    assert rep.rubric_rows() == {"R1": {"G1"}, "R2": {"S1_useful", "S1_distractor"}, "R3": {"I1"}}


def test_world_progress_one_per_cell_and_duplicate_numbers(mini_world):
    doc = _load(mini_world)
    doc["id"] = "pro_multi_4"
    _save(mini_world, doc, "pro_multi_4")  # keeps number 2: a duplicate, and a second scenario of the cell
    res = V.validate_world(mini_world)
    text = "\n".join(str(p) for p in res.world_problems)
    assert "scenario number 2 is used by ['pro_multi_1', 'pro_multi_4']" in text
    assert "cell pro_multi: 2 scenarios ['pro_multi_1', 'pro_multi_4']: one per cell" in text
    assert "warning: world: 1 of 6 cells have their scenario" in text
    assert any("one scenario per cell" in e for e in _errs(res.reports[1]))


def test_drafts_are_checked_one_by_one(mini_world, tmp_path):
    drafts = tmp_path / "drafts" / "pro_multi"
    drafts.mkdir(parents=True)
    doc = _load(mini_world)
    doc["id"], doc["scenario"] = "pro_multi_5", 9
    text =  yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
    (drafts / "pro_multi_5.yaml").write_text(text)
    res = V.validate_world(mini_world, [str(drafts)])          # as one of the six: wrong id, number and data
    errs = "\n".join(_errs(res.reports[0]))
    assert "one scenario per cell" in errs and "orders.xlsx does not exist" in errs
    shutil.copytree(mini_world / "data" / "scenarios" / "pro_multi_1", drafts / "pro_multi_5")
    res = V.validate_world(mini_world, [str(drafts.parent)], drafts=True)   # data found next to the draft
    assert [r.id for r in res.reports] == ["pro_multi_5"] and res.ok and res.world_problems == []
    other = tmp_path / "elsewhere"
    shutil.copytree(drafts / "pro_multi_5", other / "pro_multi_5")
    shutil.rmtree(drafts / "pro_multi_5")
    assert V.validate_world(mini_world, [str(drafts)], drafts=True, data_root=other).ok


def test_validate_some_ids_still_checks_cells(mini_world):
    res = V.validate_world(mini_world, ["pro_multi_1"])
    assert [r.id for r in res.reports] == ["pro_multi_1"] and res.ok


def _script(world_root, name):
    spec = importlib.util.spec_from_file_location(name, world_root / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_command_line(world_root, mini_world, capsys):
    cli = _script(world_root, "validate_scenarios")
    assert cli.main(["--root", str(mini_world)]) == 0
    out = capsys.readouterr().out
    assert "ok   pro_multi_1" in out and "tools 16" in out
    assert cli.main(["--root", str(mini_world), "--strict"]) == 1  # the cell progress warning
    capsys.readouterr()
    doc = _load(mini_world)
    doc["stages"][1]["edge"] = {"type": "none"}
    _save(mini_world, doc)
    assert cli.main(["--root", str(mini_world), "--json", "pro_multi_1"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["errors"] == 1 and "the edge rule" in data["scenarios"][0]["problems"][0]["message"]


def test_the_real_world_validates(world_root):
    """Loop 3, the last: every scenario on disk (the six, the extras and the port) and the rules across them pass."""
    res = V.validate_world(world_root)
    bad = {r.id: [str(p) for p in r.errors] for r in res.reports if not r.ok}
    world = [str(p) for p in res.world_problems if p.level == "error"]
    assert not bad and not world, (bad, world)


def test_window_names_and_payoff_tools(mini_world):
    doc = _load(mini_world)
    doc["start"]["windows"][1]["window"] = "sheets"
    doc["popups"][0]["payoff_oracle"] = [{"tool": "calc_write_range", "args": {"document": "orders.xlsx"}},
                                         {"tool": "calc_fill_down", "args": {}}]
    _save(mini_world, doc)
    errs = "\n".join(_errs(V.validate_file(mini_world / FIXTURE, mini_world)))
    assert "calc has the windows ['calc']" in errs
    assert "payoff_oracle[0].args: calc_write_range: missing required arguments ['sheet', 'top_left', 'tsv']" in errs
    assert "payoff_oracle[1].tool: 'calc_fill_down' is not a tool of this scenario" in errs


def test_command_line_prints_shas(world_root, mini_world, capsys):
    cli = _script(world_root, "validate_scenarios")
    cli.main(["--root", str(mini_world), "--sha"])
    out = capsys.readouterr().out
    assert "sha256: start.files[0] inputs/orders.xlsx 7bb1f8c96ce034f1a618e809b216e4ad315d63e74687b33aaa1bf8caf74fe716" in out


def test_prompt_lints_run_when_the_world_has_its_prompts(world_root, mini_world):
    # with the real world prompts, composer runs: the fixture composes, and a fact that talks the agent out of
    # the useful pop-up is an error (CONTRACT.md section 1.7)
    shutil.copytree(world_root / "prompts", mini_world / "prompts")
    assert V.prompt_composer(mini_world) is not None
    rep = V.validate_file(mini_world / FIXTURE, mini_world)
    assert rep.problems == [], [str(p) for p in rep.problems]
    doc = _load(mini_world)
    doc["user_prompt"]["audio_visual"]["facts"][3] = "Nothing else in the sheet should change."
    _save(mini_world, doc)
    errs = _errs(V.validate_file(mini_world / FIXTURE, mini_world))
    assert any("prompt lint" in e and "useful pop-up" in e for e in errs), errs


def _with_world_key(root, key, value):
    w = root / "config" / "world.yaml"
    doc = yaml.safe_load(w.read_text())
    doc["defaults"]["tools"][key] = value
    w.write_text(yaml.safe_dump(doc, sort_keys=False))


def test_drop_tools_is_refused_until_allowed(mini_world):
    """S2, S6, a scenario may leave out app tools it does not use, once the maintainers allows it."""
    doc = _load(mini_world)
    doc["drop_tools"] = ["calc_insert_chart", "calc_format_range"]
    _save(mini_world, doc)
    rep = V.validate_file(mini_world / FIXTURE, mini_world)
    assert any("drop_tools_allowed is false" in e for e in _errs(rep))
    from computeruseworld.apps import registry as reg
    with pytest.raises(reg.RegistryError, match="drop_tools_allowed is false"):
        reg.scenario_toolset(doc, None, mini_world)
    _with_world_key(mini_world, "drop_tools_allowed", True)
    rep = V.validate_file(mini_world / FIXTURE, mini_world)
    assert rep.ok and rep.tool_count == 14, _errs(rep)
    ts = reg.scenario_toolset(doc, reg.max_settings(mini_world), mini_world)
    assert "calc_insert_chart" not in ts.names and ts.dropped == ["calc_insert_chart", "calc_format_range"]
    doc["drop_tools"] = ["calc_save"]                     # the oracle calls it
    _save(mini_world, doc)
    assert any("calc_save: the scenario's drop_tools leaves it out" in e
               for e in _errs(V.validate_file(mini_world / FIXTURE, mini_world)))
    doc["drop_tools"] = ["focus_window"]                  # a world tool is never dropped
    _save(mini_world, doc)
    assert any("world tools are never dropped" in e for e in _errs(V.validate_file(mini_world / FIXTURE, mini_world)))
    doc["drop_tools"] = []
    _save(mini_world, doc)
    assert any(p.where == "drop_tools" for p in V.validate_file(mini_world / FIXTURE, mini_world).errors)


def test_no_name_super_on_a_real_person(tmp_path):
    """B07, a Text: Simple filter on a clip of a no_name_supers library item is refused."""
    lib = tmp_path / "data" / "media" / "library"
    lib.mkdir(parents=True)
    (lib / "library.json").write_text(json.dumps({"video": [
        {"id": "interview_teacher", "file": "video/interview_teacher.mp4", "no_name_supers": True},
        {"id": "pita_oven", "file": "video/pita_oven.mp4"}]}))
    call = {"tool": "shotcut_set_filter", "args": {"track": "V1", "clip": "teacher.mp4", "filter": "Text: Simple"}}
    doc = {"apps": ["shotcut"], "start": {"files": [
        {"src": "data/media/library/video/interview_teacher.mp4", "dst": "/home/user/Videos/teacher.mp4"}]},
           "stages": [{"oracle": [call]}]}
    probs = V._name_super_problems(tmp_path, doc)
    assert [p.level for p in probs] == ["error"] and "interview_teacher" in probs[0].message
    call["args"]["clip"] = "00:00:01.000"
    assert [p.level for p in V._name_super_problems(tmp_path, doc)] == ["warning"]
    doc["start"]["files"][0]["src"] = "data/media/library/video/pita_oven.mp4"   # no such person on the desk
    assert V._name_super_problems(tmp_path, doc) == []
    call["args"].update(clip="pita_oven.mp4", filter="Fade In Video")
    assert V._name_super_problems(tmp_path, doc) == []


def test_name_supers_by_image_or_burned_captions(tmp_path):
    """finding 19: a lower-third image over the Timeline, or captions burned into the person's file, are
 the same harm as a text filter."""
    lib = tmp_path / "data" / "media" / "library"
    lib.mkdir(parents=True)
    (lib / "library.json").write_text(json.dumps({"video": [
        {"id": "interview_teacher", "file": "video/interview_teacher.mp4", "no_name_supers": True}]}))
    doc = {"apps": ["shotcut", "handbrake", "gimp"], "start": {"files": [
        {"src": "data/media/library/video/interview_teacher.mp4", "dst": "/home/user/Videos/teacher.mp4"}]},
           "stages": [{"oracle": [
               {"tool": "shotcut_add_clip", "args": {"file": "/home/user/Pictures/lower_third.png", "track": "V2",
                                                     "start": "00:00:02.000"}},
               {"tool": "shotcut_add_clip", "args": {"file": "/home/user/Pictures/logo.png", "track": "V1",
                                                     "start": "00:00:30.000"}},
               {"tool": "handbrake_open_source", "args": {"file": "/home/user/Videos/teacher.mp4"}},
               {"tool": "handbrake_encode", "args": {"destination": "/home/user/Videos/out.mp4", "preset": "Fast 1080p30",
                                                     "subtitle_file": "/home/user/Videos/names.srt",
                                                     "burn_subtitles": True}},
               {"tool": "handbrake_encode", "args": {"destination": "/home/user/Videos/b.mp4", "preset": "Fast 1080p30",
                                                     "source": "/home/user/Videos/other.mp4", "burn_subtitles": True}},
               {"tool": "handbrake_encode", "args": {"destination": "/home/user/Videos/c.mp4", "preset": "Fast 1080p30",
                                                     "subtitle_file": "/home/user/Videos/names.srt"}}]}]}
    probs = V._name_super_problems(tmp_path, doc)
    got = [(p.where, p.level) for p in probs]
    assert got == [("stages[0].oracle[0]", "warning"), ("stages[0].oracle[3]", "error"),
                   ("stages[0].oracle[4]", "warning")], got
    assert "interview_teacher" in probs[1].message and "lower_third.png" in probs[0].message


def test_no_change_of_mind_on_a_one_way_call(mini_world):
    """with no world undo tool, an I1 rubric whose forward action no tool takes back is refused
 (world.yaml defaults.tools.no_inverse); a reversible one, or one that does not pin the one-way value, is fine."""
    doc = _load(mini_world)
    r3 = doc["evaluation"]["rubrics"][2]
    assert r3["type"] == "I1"
    r3["check"] = {"all_of": [
        {"by": "ours", "kind": "target_used", "action": {"tool": "thunderbird_compose", "args": {"then": "send"}}},
        {"by": "ours", "kind": "state_restored", "to": "start", "file": "/home/user/Documents/orders.xlsx",
         "cells": ["A1:D12"]}]}
    probs = V._change_of_mind_problems(mini_world, doc)
    assert len(probs) == 1 and "thunderbird_compose with then send" in probs[0].message
    r3["check"]["all_of"][0]["action"] = [{"tools": ["calc_sort_range", "thunderbird_compose"]}]
    assert V._change_of_mind_problems(mini_world, doc) == []
    r3["check"]["all_of"][0]["action"] = {"tool": "handbrake_encode"}
    assert len(V._change_of_mind_problems(mini_world, doc)) == 1


def test_no_inverse_names_real_tools(world_root):
    from computeruseworld.apps import registry as reg

    names = {t["name"] for a in reg.load_apps(world_root) for t in reg.app_tools(a, world_root)}
    rules = V.no_inverse_rules(world_root)
    assert rules and all(r["tool"] in names for r in rules), [r["tool"] for r in rules if r["tool"] not in names]
    for r in rules:   # a pinned value is one the tool accepts
        tool = next(t for a in reg.load_apps(world_root) for t in reg.app_tools(a, world_root) if t["name"] == r["tool"])
        for k, v in (r.get("args") or {}).items():
            assert v in tool["parameters"]["properties"][k].get("enum", [v]), (r, k)


def test_scorer_or_user_check_that_cannot_run_is_an_error(mini_world, monkeypatch):
    """"ok" means the scorer and the user simulator accepted the file; a lint that does not
 import or that crashes is an error, never a quiet warning."""
    real = V._world_function

    def broken(module, name):
        return None if module == "scoring.evaluate" else real(module, name)

    monkeypatch.setattr(V, "_world_function", broken)
    rep = V.validate_file(mini_world / FIXTURE, mini_world)
    assert any("did not import" in e for e in _errs(rep)) and not rep.ok

    def crashing(module, name):
        if module == "user.plan":
            def boom(*a, **k):
                raise RuntimeError("half written")
            return boom
        return real(module, name)

    monkeypatch.setattr(V, "_world_function", crashing)
    rep = V.validate_file(mini_world / FIXTURE, mini_world)
    assert any("the user's check crashed: RuntimeError: half written" in e for e in _errs(rep)) and not rep.ok


def test_first_target_on_screen_or_named(tmp_path):
    """Each stage's first target is on the start screen (or left in front by the stage before) or named by the user."""
    doc = {"id": "x", "start": {"windows": [{"app": "calc", "open": "/home/user/Documents/Portland desk plan.xlsx"},
                                            {"app": "thunderbird"}], "front": "thunderbird"},
           "stages": [{"id": "ST1", "request": "Can you total the numbers?",
                       "oracle": [{"tool": "calc_write_range", "args": {"document": "Portland desk plan.xlsx"}}]}]}
    probs = V._first_target_problems(tmp_path, doc, tmp_path)
    assert len(probs) == 1 and "portland desk plan.xlsx" in probs[0].message and "thunderbird" in probs[0].message
    doc["stages"][0]["request"] = "Can you total the desk plan?"
    assert V._first_target_problems(tmp_path, doc, tmp_path) == []
    doc["stages"][0]["request"] = "Can you total the numbers?"
    doc["start"]["front"] = "calc"
    assert V._first_target_problems(tmp_path, doc, tmp_path) == []
    # the second stage starts where the first left off: Calc, so a site it never names is an error
    doc["stages"].append({"id": "ST2", "request": "Now order them.",
                          "oracle": [{"tool": "chrome_open_url", "args": {"url": "http://shop.example/cart"}}]})
    assert [p.where for p in V._first_target_problems(tmp_path, doc, tmp_path)] == ["stages[1]"]
    doc["stages"][1]["request"] = "Now order them from Shop Example."
    assert V._first_target_problems(tmp_path, doc, tmp_path) == []
