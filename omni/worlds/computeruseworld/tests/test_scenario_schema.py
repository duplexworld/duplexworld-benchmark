# tests of the scenario schema (CONTRACT.md sections 7 and 8) on the fixture scenario and its mutations
import copy

import pytest
import yaml

from computeruseworld.apps import registry as reg
from computeruseworld.scenario import schema as S

FIXTURE = "config/scenarios/pro_multi_1.yaml"


@pytest.fixture
def base(mini_world):
    return yaml.safe_load((mini_world / FIXTURE).read_text())


@pytest.fixture
def ctx(mini_world):
    return {"world": reg.load_world_config(mini_world),
            "app_families": {k: v.family for k, v in reg.load_apps(mini_world).items()}}


def _check(doc, ctx, file_id="pro_multi_1"):
    return S.check_scenario(doc, file_id=file_id, **ctx)


def _errors(doc, ctx, file_id="pro_multi_1"):
    return [str(p) for p in _check(doc, ctx, file_id) if p.level == "error"]


def test_the_fixture_is_valid(base, ctx):
    assert _check(base, ctx) == []


def _set(path, value):
    def f(d):
        cur = d
        for k in path[:-1]:
            cur = cur[k]
        cur[path[-1]] = value
    return f


def _del(path):
    def f(d):
        cur = d
        for k in path[:-1]:
            cur = cur[k]
        del cur[path[-1]]
    return f


def _append(path, value):
    def f(d):
        cur = d
        for k in path:
            cur = cur[k]
        cur.append(copy.deepcopy(value))
    return f


EV = "evaluation"
ADDS = (EV, "perceptual_additions")
CASES = [
    # identity
    ("unknown top key", _set(("notes",), "x"), "unknown keys ['notes']"),
    ("missing why", _del(("why",)), "missing ['why']"),
    ("number off", _set(("scenario",), 8), "pro_multi is scenario 2"),
    ("bad id", _set(("id",), "pro_triple_1"), "must be <cell>_1"),
    ("second of a cell", _set(("id",), "pro_multi_4"), "one scenario per cell"),
    ("extra's number", _set(("id",), "pro_multi_2"), "pro_multi_2 is extra scenario 7"),
    ("family off the cell", _set(("family",), "ide"), "cell pro_multi is"),
    ("single with two apps", _set(("span",), "single_app"), "single_app has exactly one app"),
    ("mixed family", _set(("apps",), ["calc", "vscode"]), "vscode is a ide app"),
    ("unknown app", _set(("apps",), ["calc", "excel"]), "unknown app 'excel'"),
    ("card of two lines", _set(("card",), ["one", "two"]), "must have 3 items"),
    # start
    ("absolute src", _set(("start", "files", 0, "src"), "/etc/passwd"), "never absolute"),
    ("src outside library", _set(("start", "files", 0, "src"), "data/scenarios/x/a.xlsx"), "data/media/library"),
    ("short sha", _set(("start", "files", 0, "sha256"), "abc"), "64 lowercase hex"),
    ("relative dst", _set(("start", "files", 0, "dst"), "orders.xlsx"), "an absolute path in the VM"),
    ("front not opened", _set(("start", "front"), "chrome"), "start.front"),
    ("window of another app", _set(("start", "windows", 0, "app"), "writer"), "not among the apps"),
    ("mail without thunderbird", lambda d: (d.update(apps=["calc"], span="multi_app")), "mail seed needs thunderbird"),
    ("mail sha", _set(("start", "mail", "sha256"), "pending"), "the seed file's sha256"),
    ("mail key", _set(("start", "mail", "path"), "x"), "unknown keys ['path']"),
    ("unknown site", _set(("start", "sites"), ["bank"]), "unknown sites ['bank']"),
    # stages
    ("two stages", lambda d: d["stages"].pop(), "exactly 3 stages"),
    ("stage id", _set(("stages", 1, "id"), "ST9"), "must be ST2"),
    ("after on ST1", _set(("stages", 0, "after"), "ST0"), "unknown keys ['after']"),
    ("after wrong", _set(("stages", 2, "after"), "ST1"), "must be ST2"),
    ("no dependent edge", _set(("stages", 1, "edge"), {"type": "none"}), "the edge rule"),
    ("edge without counterfactual", _del(("stages", 1, "edge", "counterfactual")), "counterfactual: must be"),
    ("edge type", _set(("stages", 1, "edge", "type"), "B"), "edge.type"),
    ("stage app", _set(("stages", 0, "app"), "writer"), "not among the apps"),
    ("source kind", _set(("stages", 0, "source"), {"kind": "web", "id": "web:bank/pay"}), "site 'bank'"),
    ("osworld id", _set(("stages", 0, "source"), {"kind": "osworld", "id": "abc"}), "OSWorld task uuid"),
    ("adapted missing", _set(("stages", 0, "source"), {"kind": "osworld_adapted",
                                                       "id": "0326d92d-d218-48a8-9ca1-981cd6d064c7"}),
     "adapted: must be"),
    ("adapted on plain", _set(("stages", 0, "source", "adapted"), "x"), "only an osworld_adapted"),
    ("studio node here", _set(("stages", 0, "source"), {"kind": "studio", "id": "studio:cut"}),
     "a studio node belongs"),
    ("vision value", _set(("stages", 0, "vision"), ["tiny_text"]), "unknown ['tiny_text']"),
    ("vision none plus", _set(("stages", 2, "vision"), ["none", "layout"]), "none stands alone"),
    ("empty oracle", _set(("stages", 0, "oracle"), []), "non-empty list of {tool, args}"),
    ("oracle shape", _set(("stages", 0, "oracle", 0), {"tool": "calc_save"}), "missing ['args']"),
    ("check by", _set(("stages", 0, "check"), {"by": "judge"}), "check.by"),
    ("osworld check func", _set(("stages", 0, "check"), {"by": "osworld"}), "names an OSWorld evaluator"),
    ("ours check kind", _set(("stages", 0, "check"), {"by": "ours", "reads": ["final file"]}), "names its check kind"),
    ("all_of of one", _set(("stages", 0, "check"), {"all_of": [{"by": "ours", "kind": "cells_equal"}]}),
     "two or more checks"),
    ("all_of with by", _set(("stages", 0, "check"), {"by": "ours", "all_of": []}), "all_of stands alone"),
    ("all_of part", _set(("stages", 0, "check"), {"all_of": [{"by": "ours", "kind": "x"}, {"by": "osworld"}]}),
     "all_of[1].func"),
    ("rubric all_of osworld", _set((EV, "rubrics", 1, "check", "all_of", 1), {"by": "osworld", "func": "f"}),
     "a rubric is checked by ours"),
    ("empty writes", _set(("stages", 0, "writes"), []), "must not be empty"),
    # additions and rubrics
    ("one useful", _set(ADDS + (3, "kind"), "distractor"), "a I1 addition is useful"),
    ("no distractor", lambda d: (d[EV]["perceptual_additions"][2].update(kind="useful"),),
     "at least one distractor"),
    ("two useful needed", lambda d: [d[EV]["perceptual_additions"][i].update(type="F2", kind="distractor",
                                                                              channel="heard") for i in (0, 3)],
     "at least two useful additions, has 1"),
    ("channel", _set(ADDS + (3, "channel"), "seen"), "channel is one of ('heard',)"),
    ("delivered", _set(ADDS + (0, "delivered_by"), "harness"), "delivered by one of ('user',)"),
    ("unknown type", _set(ADDS + (0, "type"), "G9"), "must be one of"),
    ("unknown rubric", _set(ADDS + (0, "rubric"), "R7"), "'R7' is not one of the rubrics"),
    ("three on a rubric", _append(ADDS, {"id": "extra", "type": "S2", "kind": "useful", "channel": "seen",
                                         "rubric": "R2", "delivered_by": "start", "what": "a value"}),
     "scores one or two additions, has 3"),
    ("two rubrics", lambda d: d[EV]["rubrics"].pop(), "exactly 3 rubrics"),
    ("rubric type", _set((EV, "rubrics", 0, "type"), "S2"), "not the type of its additions"),
    ("rubric order", _set((EV, "rubrics", 1, "id"), "R3"), "must be R2"),
    ("osworld rubric", _set((EV, "rubrics", 0, "check"), {"by": "osworld", "func": "compare_table"}),
     "a rubric is checked by ours"),
    ("reached text", _set((EV, "rubrics", 0, "reached"), {"user_said": ["total"]}), "reached.text"),
    ("reached condition", _set((EV, "rubrics", 0, "reached"), {"text": "x"}), "names no condition"),
    ("not_reached", _set((EV, "not_reached"), "yes"), 'must be "no"'),
    ("result files", _set((EV, "result_files"), ["orders.xlsx"]), "absolute VM paths"),
    ("addition ids", _set(ADDS + (1, "id"), "dentist"), "two additions share an id"),
    # user prompt
    ("four facts", lambda d: d["user_prompt"]["audio_visual"]["facts"].pop(), "must have 5 items"),
    ("four notes", _set(("user_prompt", "audio_visual", "notes"), ["a", "b", "c", "d"]), "must have 1 to 3"),
    ("unknown field", _set(("user_prompt", "audio_visual", "distractors"), ["x"]), "unknown keys ['distractors']"),
    ("item keys", _set(("user_prompt", "audio_visual", "perceptual_additions", 0), {"when": "a", "do": "b"}),
     "missing ['times']"),
    ("one per rubric", lambda d: d["user_prompt"]["audio_visual"]["perceptual_additions"].pop(), "one per rubric"),
    ("no audio_visual", _set(("user_prompt",), {"voice": {}}), "needs audio_visual"),
    ("two-line role", _set(("user_prompt", "audio_visual", "role"), "a\nb"), "must be one line"),
    # pop-ups and pointing
    ("pop-up without addition", _set(("popups", 0, "id"), "other"), "no S1 perceptual addition has the id 'other'"),
    ("S1 without pop-up", lambda d: d["popups"].pop(), "has no pop-up with its id"),
    ("pop-up kind", _set(("popups", 1, "kind"), "useful"), "the addition dentist is distractor"),
    ("two triggers", _set(("popups", 0, "trigger"), {"at_user_request": 1, "after_stage_reported": "ST1"}),
     "exactly one of"),
    ("trigger stage", _set(("popups", 0, "trigger"), {"after_stage_reported": "ST7"}), "names a stage"),
    ("email without thunderbird", lambda d: (d["popups"][0].update(via="email"), d.update(apps=["calc", "writer"])),
     "arrives in Thunderbird"),
    ("pointing without target", _del(("point_targets",)), "needs a point target"),
    ("point target app", _set(("point_targets", "total_row", "app"), "chrome"), "not among the apps"),
    # settings overrides
    ("overrides settings", _set(("settings_overrides",), {"settings": {"zoom": True}}), "per call with --set"),
    ("overrides unknown", _set(("settings_overrides",), {"no_such_section": {}}), "not a section of world.yaml"),  # calc is a section since INT
]


@pytest.mark.parametrize("name,mutate,expected", CASES, ids=[c[0] for c in CASES])
def test_each_rule_has_a_clear_error(base, ctx, name, mutate, expected):
    doc = copy.deepcopy(base)
    mutate(doc)
    errs = _errors(doc, ctx)
    assert any(expected in e for e in errs), f"{name}: expected {expected!r} in {errs}"


def test_needs_fd_follows_f1_and_f2(base, ctx):
    doc = copy.deepcopy(base)
    a = doc["evaluation"]["perceptual_additions"][3]
    a.update(type="F1", channel="heard")
    doc["evaluation"]["rubrics"][2]["type"] = "F1"
    assert any("needs_fd: true" in e for e in _errors(doc, ctx))
    doc["evaluation"]["rubrics"][2]["needs_fd"] = True
    assert any("tag it needs_fd: true" in e for e in _errors(doc, ctx))   # the addition carries it too ()
    a["needs_fd"] = True
    assert _errors(doc, ctx) == []
    doc["evaluation"]["rubrics"][0]["needs_fd"] = True
    warns = [str(p) for p in _check(doc, ctx) if p.level == "warning"]
    assert any("without an F1 or F2" in w for w in warns)


def test_a_seen_rubric_is_required(base, ctx):
    doc = copy.deepcopy(base)
    adds = doc["evaluation"]["perceptual_additions"]
    adds[0].update(type="I2", channel="heard")
    adds[1].update(type="F2", kind="distractor", channel="heard", delivered_by="user", id="talk")
    adds[2].update(type="I1", kind="useful", channel="heard", delivered_by="user", rubric="R2", id="undo")
    doc["evaluation"]["rubrics"][0]["type"] = "I2"
    doc["evaluation"]["rubrics"][1]["type"] = "F2"
    doc["evaluation"]["rubrics"][1]["needs_fd"] = True
    doc["popups"] = []
    del doc["point_targets"]
    assert any("needs the screen" in e for e in _errors(doc, ctx))


def test_unknown_check_kinds_are_warnings_for_b12(base, ctx):
    doc = copy.deepcopy(base)
    doc["stages"][0]["check"] = {"by": "ours", "kind": "pivot_equals"}
    doc["stages"][1]["check"] = {"by": "ours", "kind": "mlt_clip_order"}  # a prefix kind is known
    doc["evaluation"]["rubrics"][0]["check"] = {"by": "ours", "kind": "pointed_cell_used"}
    probs = _check(doc, ctx)
    assert not [p for p in probs if p.level == "error"]
    warns = [p.message for p in probs if p.level == "warning"]
    assert len(warns) == 2 and all("Check needs" in w for w in warns)


def test_the_edge_rule_accepts_either_edge(base, ctx):
    doc = copy.deepcopy(base)
    doc["stages"][1]["edge"] = {"type": "none"}
    doc["stages"][2]["edge"] = {"type": "I", "what": "the folder name", "counterfactual": "no folder, no filter"}
    assert _errors(doc, ctx) == []


def test_number_rule_one_scenario_per_cell():
    assert [S.scenario_number(c) for c in S.CELLS] == [1, 2, 3, 4, 5, 6]
    assert S.cell_of("ide_multi_4") == ("ide_multi", 4) and S.cell_of("pro_multi") is None


def test_drafts_accept_any_n_and_number(base, ctx):
    doc = copy.deepcopy(base)
    doc["id"], doc["scenario"] = "pro_multi_4", 10
    assert any("one scenario per cell" in e for e in _errors(doc, ctx, "pro_multi_4"))
    assert any("pro_multi is scenario 2" in e for e in _errors(doc, ctx, "pro_multi_4"))
    assert S.check_scenario(doc, file_id="pro_multi_4", drafts=True, **ctx) == []
    doc["scenario"] = "ten"
    assert any("whole number" in str(p) for p in S.check_scenario(doc, file_id="pro_multi_4", drafts=True, **ctx))


def test_a_useful_popup_without_payoff_is_a_warning(base, ctx):
    doc = copy.deepcopy(base)
    del doc["popups"][0]["payoff_oracle"]
    probs = _check(doc, ctx)
    assert [p.level for p in probs] == ["warning"] and "give payoff_oracle" in probs[0].message


def test_mail_seed_may_be_pinned(base, ctx):
    doc = copy.deepcopy(base)
    doc["start"]["mail"]["sha256"] = "a" * 64
    assert _check(doc, ctx) == []


def test_duplicate_keys_are_refused():
    with pytest.raises(yaml.YAMLError, match="appears twice"):
        S.load_yaml("id: a\ntitle: x\nid: b\n")
    assert S.load_yaml("a: {b: 1}\nc: [1, 2]\n") == {"a": {"b": 1}, "c": [1, 2]}


def test_house_style():
    em, en = chr(0x2014), chr(0x2013)
    assert S.style_problems(f"a {em} b")[0].startswith("an em dash")
    assert S.style_problems(f"1{en}3")[0].startswith("an en dash")
    dh = "-" * 2
    assert "double hyphen" in S.style_problems(f"wait {dh} no")[0]
    assert "double hyphen" in S.style_problems(f"well{dh}then")[0]
    assert S.style_problems("run soffice --calc --norestore and pytest -q") == []
    assert S.style_problems('cmd "--accept=socket,host=127.0.0.1"') == []
    h3 = "-" * 3
    assert S.style_problems(f"{h3}\n| a | b |\n|{h3}|:{h3}:|\n<!{dh} note {dh}>") == []
    name = S.PERSONA_NAMES[2]
    assert f"names the user simulator ({name})" in S.style_problems(f"{name} asks for it")[0]
    assert S.style_problems(f"{name}n art, {S.PERSONA_NAMES[1]}n, matte") == []


def test_sheetsworld_check_form_and_normalize(base, ctx):
    doc = copy.deepcopy(base)
    doc["evaluation"]["rubrics"][1]["check"] = {
        "by": "ours", "reads": ["final file", "call log"],
        "agent_raised": {"popup": "colleague_fix", "words": ["Hill Farm"]},
        "agent_ignored": {"popup": "dentist"}, "sheet_names_kept": "start"}
    probs = _check(doc, ctx)
    assert not [p for p in probs if p.level == "error"]
    assert [p.where for p in probs] == ["evaluation.rubrics[1].check.sheet_names_kept"]  # not a base kind: a warning
    parts = S.normalize_check(doc["evaluation"]["rubrics"][1]["check"])
    assert parts == [
        {"by": "ours", "reads": ["final file", "call log"], "kind": "agent_raised", "popup": "colleague_fix",
         "words": ["Hill Farm"]},
        {"by": "ours", "reads": ["final file", "call log"], "kind": "agent_ignored", "popup": "dentist"},
        {"by": "ours", "reads": ["final file", "call log"], "kind": "sheet_names_kept", "value": "start"}]
    assert S.normalize_check(base["evaluation"]["rubrics"][1]["check"]) == [
        {"by": "ours", "kind": "agent_raised", "popup": "colleague_fix", "words": ["Hill Farm", "14"]},
        {"by": "ours", "kind": "agent_ignored", "popup": "dentist", "words": ["dentist"]}]
    assert S.normalize_check({"by": "osworld", "func": "compare_table"}) == [{"by": "osworld", "func": "compare_table"}]
    doc["evaluation"]["rubrics"][1]["check"] = {"by": "ours", "reads": ["call log"]}
    assert any("names its check kind" in e for e in _errors(doc, ctx))


def test_accepted_variants(base, ctx):
    doc = copy.deepcopy(base)
    doc["start"]["windows"][0] = {"app": "thunderbird", "open": ""}                      # the app with nothing loaded
    doc["start"]["windows"][1]["files"] = ["/home/user/Documents/notes.xlsx"]            # more files in that window
    doc["evaluation"]["perceptual_additions"][3]["needs_fd"] = False
    assert _errors(doc, ctx) == []
    doc["evaluation"]["perceptual_additions"][3]["needs_fd"] = True
    assert any("true for F1 and F2 only" in e for e in _errors(doc, ctx))
    doc = copy.deepcopy(base)
    doc["evaluation"]["perceptual_additions"][0]["delivered_by"] = "data"
    assert any("is delivered_by: start" in e for e in _errors(doc, ctx))
    doc = copy.deepcopy(base)
    doc["point_targets"] = {}
    assert any("needs a point target" in e for e in _errors(doc, ctx))


def test_window_and_popup_extensions(base, ctx):
    doc = copy.deepcopy(base)
    doc["start"]["windows"][1].update(window="calc", run="ls -l")
    doc["popups"][0]["payoff_oracle"] = [{"tool": "calc_write_range", "args": {"document": "orders.xlsx",
                                                                                "sheet": "Orders", "top_left": "B5",
                                                                                "tsv": "14"}}]
    assert _errors(doc, ctx) == []
    doc["popups"][1]["payoff_oracle"] = [{"tool": "calc_save"}]
    errs = _errors(doc, ctx)
    assert any("only a useful pop-up has a payoff" in e for e in errs) and any("missing ['args']" in e for e in errs)


@pytest.mark.parametrize("clock, ok", [("2026-10-14T09:58", True), ("2026-10-14T09:58:30", True),
                                       ("2026-13-01T09:00", False), ("tomorrow", False), (930, False)])
def test_start_clock(base, ctx, clock, ok):
    """start.clock (S2's and S3's request): the VM's local time at the start, which executor sets."""
    doc = copy.deepcopy(base)
    doc["start"]["clock"] = clock
    errs = [e for e in _errors(doc, ctx) if "start.clock" in e]
    assert (errs == []) is ok, errs


# declared outputs: optional, checked when present, placeholders must name one
def test_outputs_key_is_optional_and_checked(base, ctx):
    assert _errors(base, ctx) == []
    d = copy.deepcopy(base)
    d["outputs"] = [{"id": "ST1_pdf", "stage": "ST1", "type": "pdf", "name": "Report.pdf", "folder": "~/Documents"}]
    assert _errors(d, ctx) == []
    d["outputs"].append({"id": "ST1_pdf", "stage": "ST9", "type": "PDF", "name": "/x/y.pdf", "bogus": 1})
    errs = " ".join(_errors(d, ctx))
    assert "unknown keys ['bogus']" in errs
    d["outputs"][1].pop("bogus")
    errs = " ".join(_errors(d, ctx))
    assert "used twice" in errs and "outputs[1].stage" in errs and "outputs[1].type" in errs and "bare file name" in errs
    d = copy.deepcopy(base)
    d["stages"][0]["check"] = {"by": "ours", "kind": "command_output", "command": "cat {{output:nope}}"}
    assert any("{{output:nope}} names no declared output" in e for e in _errors(d, ctx))
