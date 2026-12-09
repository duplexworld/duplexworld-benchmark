# shared checks for tool files and coverage files (audacity, gimp, vlc), used by test_<app>_tools_and_coverage.py
"""Checks that hold for every B08 app: each agent tool maps to a registered, agent-facing op with the same arguments,
tool-style lint finds no error, notes.yaml names every tool, and every coverage oracle calls tools of the app
with arguments its schema accepts."""
import json
import os

WORLD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BANNED = ("\u2014", "\u2013", "-" * 2)


def tools(app):
    with open(os.path.join(WORLD, "tools", "apps", app, "agent", "tools.json"), encoding="utf-8") as f:
        doc = json.load(f)
    assert doc["format"] == "duplexworld-tools/1"
    return doc["tools"]


def coverage(app):
    with open(os.path.join(WORLD, "data", "apps", "coverage_%s.json" % app), encoding="utf-8") as f:
        return json.load(f)


def check_tools_map_to_ops(app, op_table):
    ops = {r["name"]: r for r in op_table}
    ts = tools(app)
    # 5 to 8 action tools plus one read-only <app>_properties tool (contract section 6)
    # gimp_undo, audacity_play, shotcut_play and handbrake_play are the one extra action tool the contract allows: <app>_undo for an app whose edits have no other way back, <app>_play for an app whose content is sound or video
    assert 5 <= len(ts) <= (10 if any(t["name"] in (app + "_undo", app + "_play") for t in ts) else 9), "%s has %d tools; the contract allows 5 to 8 plus <app>_properties" % (app, len(ts))
    assert len(ts) <= 8 or any(t["name"] == app + "_properties" for t in ts), "the 9th tool is %s_properties" % app
    for t in ts:
        assert set(t) == {"name", "description", "parameters", "background", "returns_image"}
        assert t["name"].startswith(app + "_") and len(t["name"]) <= 64
        op = ops.get("%s.%s" % (app, t["name"][len(app) + 1:]))
        assert op is not None, t["name"]
        # <app>_properties is the one read-only agent tool (contract section 6)
        assert not op["internal"] and op["class"] in ((("read",) if t["name"] == app + "_properties" else ()) + ("mutating", "view")), t["name"]
        props = set(t["parameters"]["properties"])
        assert props == set(op["args"]) | set(op["optional"]), t["name"]
        assert set(t["parameters"]["required"]) == set(op["args"]), t["name"]
        assert t["background"] is True and t["returns_image"] is False
    for app_op in ("locate", "snapshot"):
        assert ops["%s.%s" % (app, app_op)]["internal"]


def check_style(app):
    from computeruseworld.prompts import tool_style
    errors = []
    for t in tools(app):
        e, _ = tool_style.tool_problems(t, side="agent", app=app)
        errors += e
    assert errors == []
    text = json.dumps(tools(app), ensure_ascii=False)
    assert not any(b in text for b in BANNED)


def check_notes(app):
    import yaml
    with open(os.path.join(WORLD, "tools", "apps", app, "notes.yaml"), encoding="utf-8") as f:
        notes = yaml.safe_load(f)
    assert notes["modelled_on"] and set(notes["tools"]) == set(t["name"] for t in tools(app))
    with open(os.path.join(WORLD, "tools", "apps", app, "notes.yaml"), encoding="utf-8") as f:
        assert not any(b in f.read() for b in BANNED)


def arg_ok(schema, value):
    t = schema.get("type")
    if "enum" in schema and value not in schema["enum"]:
        return False
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif t == "number":
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    elif t == "boolean":
        return isinstance(value, bool)
    else:
        return True
    if not ok:
        return False
    return schema.get("minimum", value) <= value <= schema.get("maximum", value)


def check_steps(rid, steps, by):
    """Each step names a known tool and passes its schema."""
    for s in steps:
        t = by.get(s["tool"])
        assert t is not None, (rid, s["tool"])
        props, req = t["parameters"]["properties"], t["parameters"]["required"]
        assert set(s["args"]) <= set(props), (rid, s)
        assert set(req) <= set(s["args"]), (rid, s)
        for k, val in s["args"].items():
            assert arg_ok(props[k], val), (rid, s["tool"], k, val)


def check_oracles(app):
    """Every oracle step names a tool of this app and passes its schema; returns the solvable rows."""
    by = {t["name"]: t for t in tools(app)}
    cov = coverage(app)
    assert cov["app"] == app and cov["tools_file"] == "tools/apps/%s/agent/tools.json" % app
    solvable = []
    for row in cov["tasks"]:
        if row["status"] == "checker_blind":  # done as asked on screen, the checker cannot see it: measured, not counted
            assert row["oracle"] and row.get("notes") and row["status"] in cov["statuses"], row["id"]
            check_steps(row["id"], row["oracle"], by)
            v = row.get("verified")
            assert v and v.get("on_screen"), row["id"]
            continue
        if row["status"] not in ("solvable", "partial"):
            assert row["oracle"] == [] and (row.get("notes") or row["status"] == "infeasible"), row["id"]
            continue
        if row["status"] == "partial":  # reaches what the checker reads, not the way asked: says why
            assert row.get("partial_why") and row["oracle"], row["id"]
        else:
            solvable.append(row)
        assert row["oracle"], row["id"]
        check_steps(row["id"], row["oracle"], by)
    ideas = (cov.get("studio_ideas") or {}).get("tasks", [])
    if ideas:  # our own Studio ideas may chain apps (a VLC frame into GIMP)
        every = {}
        for other in ("audacity", "gimp", "vlc"):
            every.update({t["name"]: t for t in tools(other)})
        for row in ideas:
            assert row["oracle"] and row["expect"] and any(s["tool"].startswith(app + "_") for s in row["oracle"])
            check_steps(row["id"], row["oracle"], every)
    for row in (cov.get("multi_apps") or {}).get("tasks", []):
        assert app in row["apps"] and row["notes"], row["id"]
        assert (row["app_part"] == "solvable") == bool(row["oracle_part"]), row["id"]
        for s in row["oracle_part"]:
            t = by.get(s["tool"])
            assert t is not None, (row["id"], s["tool"])
            props, req = t["parameters"]["properties"], t["parameters"]["required"]
            assert set(s["args"]) <= set(props) and set(req) <= set(s["args"]), (row["id"], s)
            for k, val in s["args"].items():
                assert arg_ok(props[k], val), (row["id"], s["tool"], k, val)
    text = json.dumps(cov, ensure_ascii=False)
    assert not any(b in text for b in BANNED)
    return cov, solvable


def check_tool_uses(app):
    """Every tool has at least one use: an OSWorld task, an OSWorld multi_apps share or one of our Studio ideas, and
 each count agrees with the oracles in the file."""
    cov = coverage(app)
    uses = cov["tool_uses"]
    # <app>_properties only reads, so no oracle needs it and it has no measured use
    # <app>_properties only reads, <app>_undo only takes back and <app>_play only plays: no oracle needs them, so they have no measured use
    assert set(uses) == {t["name"] for t in tools(app) if t["name"] not in (app + "_properties", app + "_undo", app + "_play")}
    ideas = (cov.get("studio_ideas") or {}).get("tasks", [])
    for name, u in uses.items():
        # an export that stands for OSWorld's post-config is the harness's step, not a use
        assert u["osworld"] == sum(1 for r in cov["tasks"] if r["status"] == "solvable"
                                   and any(s["tool"] == name and not s.get("harness_postconfig")
                                           for s in r["oracle"])), name
        assert (cov.get("tool_uses_not_counted") or {}).get(name, {}).get("osworld_postconfig", 0) == sum(1 for r in cov["tasks"] if r["status"] == "solvable"
                                                     and any(s["tool"] == name and s.get("harness_postconfig")
                                                             for s in r["oracle"])), name
        assert u["studio_ideas"] == sum(1 for r in ideas if any(s["tool"] == name for s in r["oracle"])), name
        assert u["osworld"] + u["osworld_multi_apps"] + u["studio_ideas"] >= 1, "%s has no use at all" % name
    for row in ideas:
        if "verified" in row:
            assert row["verified"]["passed"] is True, (row["id"], row["verified"])
