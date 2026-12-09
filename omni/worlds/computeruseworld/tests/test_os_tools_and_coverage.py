# checks of tools/apps/os/agent/tools.json and data/apps/coverage_os.json (format, house style, oracles against the tool schemas); test_vscode_tools_and_coverage.py reuses these checks
import glob
import json
import os
import re
import sys

import pytest

WORLD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_OPS = os.path.join(WORLD, "src", "vm", "app_ops")
if APP_OPS not in sys.path:
    sys.path.insert(0, APP_OPS)
OSW_EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(WORLD)), "harness", "third_party", "OSWorld",
                            "evaluation_examples", "examples")
ALLOWED_KEYS = {"type", "properties", "required", "description", "enum", "items", "minItems", "maxItems",
                "minimum", "maximum"}
TOOL_FIELDS = {"name", "description", "parameters", "background", "returns_image"}
WORLD_TOOLS = {"focus_window", "cancel_pending", "zoom"}  # shared tools, allowed in oracles
IDE_APPS = ("os", "vscode")  # the IDE family (contract section 3)
BANNED = [chr(0x2014), chr(0x2013), " " + "-" * 2 + " ", "Matt", "Leo ", "Maya"]  # long dashes, the double hyphen, persona names


def load_tools(app):
    with open(os.path.join(WORLD, "tools", "apps", app, "agent", "tools.json")) as f:
        return json.load(f)


def load_coverage(app):
    with open(os.path.join(WORLD, "data", "apps", "coverage_%s.json" % app)) as f:
        return json.load(f)


def walk_schema(node, path):
    assert isinstance(node, dict), path
    bad = set(node) - ALLOWED_KEYS
    assert not bad, "%s uses %s" % (path, bad)
    if "properties" in node:
        for k, v in node["properties"].items():
            walk_schema(v, path + "." + k)
            assert v.get("description"), "%s.%s has no description" % (path, k)
    if "items" in node:
        walk_schema(node["items"], path + "[]")
    if "enum" in node:
        assert node.get("type") == "string" and all(isinstance(e, str) for e in node["enum"]), path


def check_tools(app, module):
    doc = load_tools(app)
    assert doc["format"] == "duplexworld-tools/1"
    tools = doc["tools"]
    assert 5 <= len(tools) <= 9, "contract section 6: 5 to 8 tools plus os_properties"
    names = [t["name"] for t in tools]
    assert len(set(names)) == len(names)
    for t in tools:
        assert set(t) == TOOL_FIELDS, t["name"]
        assert re.match(r"^[a-z][a-z0-9_]{0,63}$", t["name"]) and t["name"].startswith(app + "_")
        assert t["parameters"]["type"] == "object"
        walk_schema(t["parameters"], t["name"])
        assert set(t["parameters"]["required"]) <= set(t["parameters"]["properties"]), t["name"]
        assert t["background"] is True and t["returns_image"] is False
        assert "result for this call arrives with status completed" in t["description"] or \
            "A result with status completed" in t["description"] or \
            (t["name"] == app + "_properties" and "which arrives with status completed" in t["description"]), t["name"]
        text = json.dumps(t, ensure_ascii=False)
        for b in BANNED:
            assert b not in text, "%s contains %r" % (t["name"], b)
        assert module.AGENT_TOOLS[t["name"]] in module.OPS
    assert set(names) == set(module.AGENT_TOOLS)
    return {t["name"]: t for t in tools}


def check_arg(schema, value, where):
    ty = schema.get("type")
    if ty == "string":
        assert isinstance(value, str), where
        if "enum" in schema:
            assert value in schema["enum"], where
    elif ty == "integer":
        assert isinstance(value, int) and not isinstance(value, bool), where
        if "minimum" in schema:
            assert value >= schema["minimum"], where
    elif ty == "boolean":
        assert isinstance(value, bool), where
    elif ty == "array":
        assert isinstance(value, list), where
        for i, v in enumerate(value):
            check_arg(schema["items"], v, "%s[%d]" % (where, i))


def check_coverage(app, domain, tools):
    cov = load_coverage(app)
    assert cov["app"] == app and cov["osworld_domain"] == domain
    text = json.dumps(cov, ensure_ascii=False)
    for b in BANNED:
        assert b not in text, "coverage_%s.json contains %r" % (app, b)
    tasks = [t for t in cov["tasks"] if t.get("domain", domain) == domain]
    multi = [t for t in cov["tasks"] if t.get("domain") == "multi_apps"]
    assert len(tasks) + len(multi) == len(cov["tasks"]), "a task is the file's domain or multi_apps"
    # a multi_apps task of the IDE family may use both IDE apps' tools (VS Code and the desktop)
    family = {t["name"]: t for other in IDE_APPS for t in load_tools(other)["tools"]}
    statuses = {"solvable", "not_solvable", "infeasible", "excluded_network", "excluded_security"}
    for t in tasks + multi:
        assert t["status"] in statuses, t["id"]
        known = family if t in multi else tools
        if t in multi:
            assert set(t["apps"]) <= set(IDE_APPS) and len(t["apps"]) >= 1, t["id"]
            assert os.path.exists(os.path.join(OSW_EXAMPLES, "multi_apps", t["id"] + ".json")), t["id"]
        if t["status"] == "solvable":
            assert t["oracle"], "%s has no oracle" % t["id"]
        for k, step in enumerate(t["oracle"]):
            name, args = step["tool"], step["args"]
            if name in WORLD_TOOLS:
                continue
            assert name in known, "%s step %d uses unknown tool %s" % (t["id"], k, name)
            tools_for = known
            props = tools_for[name]["parameters"]["properties"]
            assert set(args) <= set(props), "%s: unknown args %s" % (t["id"], set(args) - set(props))
            assert set(tools_for[name]["parameters"]["required"]) <= set(args), "%s: missing required" % t["id"]
            for a, v in args.items():
                check_arg(props[a], v, "%s.%s" % (t["id"], a))
    s = cov["summary"]
    assert s["tasks"] == len(tasks)
    assert s["solvable_by_oracle"] == sum(t["status"] == "solvable" for t in tasks)
    assert s["live_passed"] + s["live_failed"] + s["live_not_run"] == s["solvable_by_oracle"]
    if "vm_passed" in s:  # the replay on VM, the real target
        assert s["vm_passed"] + s["vm_failed"] + s["vm_not_run"] == s["solvable_by_oracle"]
        assert s["vm_passed"] == sum(1 for t in tasks if t["status"] == "solvable" and t.get("verified_vm")
                                     and t["verified_vm"]["score"] == 1.0)
    if multi:  # request: the IDE family's multi_apps tasks, counted apart
        m = cov["multi_apps_summary"]
        assert m["tasks"] == len(multi) and len({t["id"] for t in multi}) == len(multi)
        assert m["solvable_by_oracle"] == sum(t["status"] == "solvable" for t in multi)
        assert m["vm_passed"] + m["vm_failed"] + m["vm_not_run"] == m["solvable_by_oracle"]
        assert m["vm_passed"] == sum(1 for t in multi if t["status"] == "solvable" and t.get("verified_vm")
                                     and t["verified_vm"]["score"] == 1.0)
    if os.path.isdir(os.path.join(OSW_EXAMPLES, domain)):
        ids = sorted(os.path.basename(p)[:-5] for p in glob.glob(os.path.join(OSW_EXAMPLES, domain, "*.json")))
        assert sorted(t["id"] for t in tasks) == ids, "every OSWorld task of the domain, once"
    return cov


def test_os_tools_file():
    import os_desktop
    check_tools("os", os_desktop)


def test_os_coverage_oracles_match_tools():
    import os_desktop
    tools = check_tools("os", os_desktop)
    cov = check_coverage("os", "os", tools)
    assert cov["summary"]["solvable_fraction_of_feasible"] >= 0.8
