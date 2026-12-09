# checks of the thunderbird tools file, its notes for TOOLS.md, and the measured OSWorld coverage
"""tools/apps/thunderbird/agent/tools.json against the ops it runs, the tool style lint, the house style, and
data/apps/coverage_thunderbird.json against the tools (every oracle call is a real tool with real arguments)."""
import json
import re

import pytest
import yaml

from computeruseworld.prompts import tool_style
from computeruseworld.vm.app_ops import core, thunderbird  # noqa: F401  (registers the thunderbird ops)

FIELDS = ("name", "description", "parameters", "background", "returns_image")
BANNED = ("\u2014", "\u2013", "-" * 2)   # em dash, en dash, double hyphen (written as escapes)


@pytest.fixture
def tools(world_root):
    return json.loads((world_root / "tools/apps/thunderbird/agent/tools.json").read_text())


def test_tools_file_format_and_count(tools):
    assert tools["format"] == "duplexworld-tools/1"
    names = [t["name"] for t in tools["tools"]]
    assert 5 <= len(names) <= 9 and len(set(names)) == len(names)
    for t in tools["tools"]:
        assert tuple(t) == FIELDS or set(t) == set(FIELDS), t["name"]
        assert re.match(r"^thunderbird_[a-z_]+$", t["name"]) and len(t["name"]) <= 64
        assert t["parameters"]["type"] == "object" and t["returns_image"] is False
        assert t["background"] is True and t["description"].endswith(".")


def test_every_tool_runs_its_op_with_the_same_arguments(tools):
    for t in tools["tools"]:
        spec = core.DEFAULT.ops.get(t["name"].replace("_", ".", 1))
        assert spec is not None and not spec.internal, t["name"]
        props = set(t["parameters"]["properties"])
        assert props <= set(spec.args) | set(spec.optional), (t["name"], props - set(spec.args) - set(spec.optional))
        assert set(spec.args) <= set(t["parameters"].get("required", [])), t["name"]
        assert set(t["parameters"].get("required", [])) <= props


def test_tool_style_lint_is_clean(world_root):
    errors, _warnings = tool_style.file_problems(world_root / "tools/apps/thunderbird/agent/tools.json")
    assert errors == []


def test_house_style_in_every_b05_text_file(world_root):
    files = ["tools/apps/thunderbird/agent/tools.json", "tools/apps/thunderbird/notes.yaml",
             "data/apps/coverage_thunderbird.json"]
    files += [("src/vm/mail/%s" % n) for n in ("__init__.py", "bridge.py", "build_xpi.py", "maildir.py",
                                              "mailserver.py", "mboxstore.py", "message.py", "profile.py",
                                              "seed.py", "tbproc.py", "dovecot-preauth.conf", "addon/manifest.json",
                                              "addon/background.js", "addon/api/implementation.js",
                                              "addon/api/schema.json")]
    files += ["src/vm/app_ops/thunderbird.py"]
    files += ["tests/%s" % p.name for p in sorted((world_root / "tests").glob("test_thunderbird_*.py"))]
    for f in files:
        text = (world_root / f).read_text(encoding="utf-8")
        for b in BANNED:
            # a double hyphen is allowed only as syntax: a command-line flag (followed by a letter) or, in the
            # tests' raw messages, a MIME boundary line (two hyphens and the boundary, and the same with two more at the end)
            hits = [m.start() for m in re.finditer(re.escape(b), text)]
            if b == "-" * 2:
                hits = [h for h in hits if not re.match(b + "[a-z]", text[h:h + 3])]
                if f.startswith("tests/"):
                    hits = [h for h in hits if not re.match(b + "[A-Z]", text[h:h + 3])
                            and not (text[h - 1:h].isupper() and text[h + 2:h + 3] == "\\")]
            assert not hits, "%s has %r" % (f, b)


def test_notes_name_a_precedent_for_every_tool(world_root, tools):
    notes = yaml.safe_load((world_root / "tools/apps/thunderbird/notes.yaml").read_text())
    assert notes["modelled_on"].strip()
    assert set(notes["tools"]) == {t["name"] for t in tools["tools"]}
    assert all(isinstance(v, str) and v.strip() for v in notes["tools"].values())


def _world_tools(world_root):
    out = {}
    for f in sorted((world_root / "tools").glob("**/agent/tools.json")):
        for t in json.loads(f.read_text())["tools"]:
            out[t["name"]] = t
    return out


def _real_call(call, by_name):
    tool = by_name[call["tool"]]
    assert set(call["args"]) <= set(tool["parameters"]["properties"]), call
    assert set(tool["parameters"].get("required", [])) <= set(call["args"]), call


def test_coverage_oracles_are_real_tool_calls(world_root, tools):
    cov = json.loads((world_root / "data/apps/coverage_thunderbird.json").read_text())
    by_name = {t["name"]: t for t in tools["tools"]}
    single = [t for t in cov["tasks"] if t.get("domain", "thunderbird") == "thunderbird"]
    s = cov["summary"]
    assert s["tasks"] == len(single) == 15
    assert s["feasible"] == s["tasks"] - s["infeasible"]
    assert s["solvable_by_oracle"] == sum(1 for t in single if t["status"] == "solvable")
    assert s["live_passed"] + s["live_failed"] + s["live_not_run"] == s["solvable_by_oracle"]
    for t in single:
        assert t["status"] in cov["statuses"]
        if t["status"] != "solvable":
            assert t.get("why")
            continue
        for call in t["oracle"]:
            _real_call(call, by_name)


def test_multi_apps_entries_say_why_and_use_real_tools(world_root):
    """OSWorld's mixed tasks with a Thunderbird part: a status for the whole task with a reason, what
 the mail tools do of it, and oracles made of real tools of the world."""
    cov = json.loads((world_root / "data/apps/coverage_thunderbird.json").read_text())
    multi = [t for t in cov["tasks"] if t.get("domain") == "multi_apps"]
    assert len(multi) == cov["multi_apps_summary"]["tasks_with_a_thunderbird_part"] == 10
    world = _world_tools(world_root)
    examples = world_root.parents[1] / "harness" / "third_party" / "OSWorld" / "evaluation_examples" / "examples"
    for t in multi:
        assert t["status"] in cov["statuses"] and t.get("why"), t["id"]
        assert t["thunderbird_part"] in ("solvable", "not_solvable"), t["id"]
        if (examples / "multi_apps").is_dir():
            assert (examples / "multi_apps" / (t["id"] + ".json")).is_file(), t["id"]
        for key in ("oracle", "oracle_if_open"):
            for call in t.get(key) or []:
                _real_call(call, world)
    assert set(cov["multi_apps_summary"]["not_listed"]).isdisjoint({t["id"] for t in multi})


def test_solvable_multi_apps_tasks_passed_whole(world_root):
    """A multi_apps task is solvable only with an oracle for the whole task that OSWorld's own check passed."""
    cov = json.loads((world_root / "data/apps/coverage_thunderbird.json").read_text())
    multi = [t for t in cov["tasks"] if t.get("domain") == "multi_apps"]
    for t in multi:
        if t["status"] != "solvable" or t.get("verified_by"):
            continue
        assert t.get("oracle") and (t.get("measured") or {}).get("whole_task_score") == 1.0, t["id"]
    assert cov["multi_apps_summary"]["solvable"] == sum(1 for t in multi if t["status"] == "solvable") == 3


def test_own_ideas_measure_the_sending_tools(world_root, tools):
    """thunderbird_compose had no measured use outside the scenarios. The own ideas (mail_ideas.py)
 each passed mail_state after the oracle and failed it before, with a wrong variant failing too, and the
 tool_uses counts are the oracles' calls."""
    cov = json.loads((world_root / "data/apps/coverage_thunderbird.json").read_text())
    ideas = cov["own_ideas"]
    by_name = {t["name"]: t for t in tools["tools"]}
    assert ideas["summary"]["ideas"] == len(ideas["tasks"]) >= 2
    assert ideas["summary"]["live_passed"] == sum(1 for t in ideas["tasks"] if t["live"] == "passed")
    for t in ideas["tasks"]:
        for call in t["oracle"]:
            _real_call(call, by_name)
        m = t["measured"]
        if t["live"] == "passed":
            assert m["before"][0]["passed"] is False and all(x["passed"] is True for x in m["after"])
            assert m["wrong_variant"]["passed"] is False
    uses = cov["tool_uses"]
    assert set(uses) == set(by_name) - {"thunderbird_properties"}  # read-only, no measured use
    assert uses["thunderbird_compose"]["own_ideas"] >= 2
    n = sum(1 for t in ideas["tasks"] for c in t["oracle"] if c["tool"] == "thunderbird_compose")
    assert uses["thunderbird_compose"]["own_ideas"] == n
    single = sum(1 for t in cov["tasks"] if t["domain"] == "thunderbird" for c in t.get("oracle") or []
                 if c["tool"] == "thunderbird_create_folder")
    assert uses["thunderbird_create_folder"]["osworld"] == single


def test_professional_tool_budget(world_root, tools):
    """Contract section 6: shared tools plus each app's tools, at most 24 (aim 20). Thunderbird with Calc is 21."""
    from computeruseworld.apps import registry as reg
    limit = reg.tool_limits(world_root)["refuse_above"]
    shared = sum(len(json.loads((world_root / f).read_text())["tools"])
                 for f in ("tools/shared/agent/tools.json", "tools/audio_visual/agent/tools.json"))
    for other in ("calc", "writer", "impress", "chrome"):
        p = world_root / ("tools/apps/%s/agent/tools.json" % other)
        if p.is_file():
            n = shared + len(tools["tools"]) + len(json.loads(p.read_text())["tools"])
            assert limit is None or n <= limit, (other, n)   # world.yaml sets no hard limit for now
