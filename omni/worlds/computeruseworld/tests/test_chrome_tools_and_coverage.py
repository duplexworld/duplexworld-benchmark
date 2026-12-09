# the owner offline checks of the chrome tools file, its notes, the coverage file and chrome.py's helpers
"""The chrome tools file follows the world's rules, and the coverage file agrees with OSWorld's task folder and with the
tools: every oracle calls only tools that exist, with arguments their schema allows. Also chrome.py's time budget
and its keyboard answer to Chrome's folder chooser, with the keys recorded instead of sent."""
import json
import re
import sys

import pytest
import yaml

from test_chrome_kit import APP_OPS, COVERAGE_FILE, OSWORLD, TOOLS_FILE, WORLD

if str(APP_OPS) not in sys.path:
    sys.path.insert(0, str(APP_OPS))
import chrome  # noqa: E402

TOOLS = json.loads(TOOLS_FILE.read_text())["tools"]
BY_NAME = dict((t["name"], t) for t in TOOLS)
COV = json.loads(COVERAGE_FILE.read_text())
CHROME_TASKS = [t for t in COV["tasks"] if t.get("domain", "chrome") == "chrome"]
MULTI_TASKS = [t for t in COV["tasks"] if t.get("domain") == "multi_apps"]
DASHES = re.compile(u"[\u2012\u2013\u2014\u2015]| " + "-" * 2 + " ")  # dash characters, or a double hyphen as punctuation


def test_tools_file_shape():
    assert json.loads(TOOLS_FILE.read_text())["format"] == "duplexworld-tools/1"
    assert 5 <= len(TOOLS) <= 9  # 8 action tools plus the read-only chrome_properties (contract section 6)
    for t in TOOLS:
        assert set(t) == {"name", "description", "parameters", "background", "returns_image"}, t["name"]
        assert re.match(r"^chrome_[a-z_]+$", t["name"]) and len(t["name"]) <= 64
        assert t["background"] is True and t["returns_image"] is False
        assert "This runs in the background: the call only queues the action" in t["description"]
        assert len(t["description"].split()) <= 120, t["name"]
        p = t["parameters"]
        assert p["type"] == "object" and set(p["required"]) <= set(p["properties"])
        for name, prop in p["properties"].items():
            assert prop.get("description"), (t["name"], name)


def test_no_dashes_in_the_files_b04_owns():
    for path in [TOOLS_FILE, COVERAGE_FILE, WORLD / "tools/apps/chrome/notes.yaml", APP_OPS / "chrome.py"] + sorted(
            (WORLD / "tests").glob("test_chrome_*.py")):
        text = path.read_text(encoding="utf-8")
        assert not DASHES.search(text), path
    for line in (APP_OPS / "chrome.py").read_text().splitlines():  # "--" only as a command-line flag
        for m in re.finditer(r"--", line):
            assert re.match(r"--[a-z]", line[m.start():]), line


def test_notes_name_every_tool():
    notes = yaml.safe_load((WORLD / "tools/apps/chrome/notes.yaml").read_text())
    assert set(notes) <= {"modelled_on", "coverage_case", "tools", "front"}
    assert set(notes["tools"]) == set(BY_NAME)
    front = dict(notes["front"])
    assert front.pop("plain") and set(front) == set(BY_NAME)  # every tool says whether it raises Chrome
    for name, said in front.items():
        assert said == "never" or said.split(":")[0].split(",")[0] in ("always", "sometimes", "never"), (name, said)


def test_coverage_lists_every_osworld_chrome_task_once():
    folder = OSWORLD / "evaluation_examples" / "examples" / "chrome"
    if not folder.is_dir():
        pytest.skip("OSWorld's task folder is not here")
    ids = sorted(p.stem for p in folder.glob("*.json"))
    assert sorted(t["id"] for t in CHROME_TASKS) == ids
    for t in CHROME_TASKS:
        spec = json.loads((folder / (t["id"] + ".json")).read_text())
        funcs = spec["evaluator"]["func"]
        assert t["checker"] == (funcs if isinstance(funcs, list) else [funcs]), t["id"]
        assert (t["status"] == "infeasible") == (funcs == "infeasible"), t["id"]


def test_coverage_summary_matches_the_tasks():
    s, tasks = COV["summary"], CHROME_TASKS
    count = lambda st: sum(1 for t in tasks if t["status"] == st)  # noqa: E731
    assert s["tasks"] == len(tasks)
    assert s["infeasible"] == count("infeasible") and s["excluded_network"] == count("excluded_network")
    assert s["not_solvable"] == count("not_solvable") and s["solvable_by_oracle"] == count("solvable")
    assert s["feasible"] == len(tasks) - s["infeasible"]
    assert s["live_passed"] + s["live_failed"] + s["live_not_run"] == s["solvable_by_oracle"]
    assert s["live_passed"] == sum(1 for t in tasks if t.get("verified") == "live_passed")
    assert s["live_failed"] == sum(1 for t in tasks if t.get("verified") == "live_failed")


def _check_args(tool, args):
    p = BY_NAME[tool]["parameters"]
    assert set(p["required"]) <= set(args), (tool, args)
    for k, v in args.items():
        prop = p["properties"][k]
        if "enum" in prop:
            assert v in prop["enum"], (tool, k, v)
        if prop["type"] == "string":
            assert isinstance(v, str)
        if prop["type"] == "integer":
            assert isinstance(v, int) and v >= prop.get("minimum", 1)


def test_every_oracle_uses_only_existing_tools_with_valid_arguments():
    for t in CHROME_TASKS:
        if t["status"] != "solvable":
            assert t["oracle"] == [], t["id"]
            continue
        assert t["oracle"], t["id"]
        for step in t["oracle"]:
            assert step["tool"] in BY_NAME, (t["id"], step)
            _check_args(step["tool"], step.get("args", {}))
        for s in t.get("live", {}).get("stand_ins", []):
            assert s["url"].startswith("https://") and s["path"].startswith("osworld/") and s["title"]


def _world_tools():
    out = {}
    for f in sorted((WORLD / "tools").glob("**/agent/tools.json")):
        for t in json.loads(f.read_text())["tools"]:
            out[t["name"]] = t
    return out


def test_multi_apps_entries_cover_every_osworld_task_that_lists_chrome():
    folder = OSWORLD / "evaluation_examples" / "examples" / "multi_apps"
    if not folder.is_dir():
        pytest.skip("OSWorld's task folder is not here")
    want = {}
    for p in folder.glob("*.json"):
        spec = json.loads(p.read_text())
        if "chrome" in spec.get("related_apps", []) or "google-chrome" in spec.get("related_apps", []):
            want[spec["id"]] = spec
    assert sorted(t["id"] for t in MULTI_TASKS) == sorted(want)
    tools = _world_tools()
    for t in MULTI_TASKS:
        funcs = want[t["id"]]["evaluator"]["func"]
        assert t["checker"] == (funcs if isinstance(funcs, list) else [funcs]), t["id"]
        assert t["status"] in ("solvable", "excluded_network", "unknown", "not_solvable"), t["id"]
        assert t["chrome_status"] in ("solvable", "excluded_network", "not_needed", "not_solvable"), t["id"]
        assert (t["status"] == "excluded_network") == bool(t["needs"]), t["id"]
        assert (t["status"] == "solvable") == bool(t["oracle"]), t["id"]
        for step in t["oracle"]:  # every app's tools, as each owner's tools file defines them
            assert step["tool"] in tools, (t["id"], step)
            props = tools[step["tool"]]["parameters"]
            assert set(props.get("required", [])) <= set(step["args"]) <= set(props["properties"]), (t["id"], step)
    s = COV["summary_multi_apps"]
    assert s["tasks"] == len(MULTI_TASKS)
    assert s["excluded_network"] + s["solvable_by_oracle"] + s["unknown_chrome_not_needed"] == len(MULTI_TASKS)
    assert s["live_passed"] == sum(1 for t in MULTI_TASKS if t.get("verified") == "live_passed")
    assert s["chrome_part_live_passed"] == s["live_passed"] + sum(
        1 for t in MULTI_TASKS if (t.get("live") or {}).get("chrome_part", {}).get("passed"))


def test_live_results_name_the_chrome_and_the_time():
    for t in COV["tasks"]:
        lv = t.get("live") or {}
        if "passed" in lv:
            assert t["verified"] == ("live_passed" if lv["passed"] else "live_failed"), t["id"]
            assert lv["chrome"] and re.match(r"^2026-\d\d-\d\d \d\d:\d\d:\d\d$", lv["at"]), t["id"]


def test_settings_are_the_tool_enum_and_each_has_a_setter():
    enum = BY_NAME["chrome_change_setting"]["parameters"]["properties"]["setting"]["enum"]
    # the enum is the words on Chrome's pages; each maps to one setting, and every setting is reachable
    ids = [chrome.setting_id(label) for label in enum]
    assert None not in ids and len(set(ids)) == len(enum)
    assert set(ids) | {"homepage"} == set(chrome.SETTINGS)
    special = {"delete_history", "delete_site_data", "add_extension", "remove_extension"}
    for name in set(chrome.SETTINGS) - special:
        assert callable(getattr(chrome, "_set_" + name)), name


@pytest.mark.parametrize("named, want", [
    ("do_not_track", "do_not_track"), ("Send a \u2018Do Not Track\u2019 request with your browsing traffic", "do_not_track"),
    ("On start-up", "startup_pages"), ("on startup", "startup_pages"), ("Name your Chromium profile", "profile_name"),
    ("Delete data sites that have been saved to your device when you close all windows", "clear_cookies_on_close"),
    ("Location", "download_folder"), ("Show Home button", "show_home_button"), ("homepage", "homepage"),
    ("Load unpacked", "add_extension"), ("pop-ups and redirects", None)])
def test_a_setting_is_named_by_its_label_or_its_old_id(named, want):
    assert chrome.setting_id(named) == want


def test_every_op_runs_inside_its_time_budget(monkeypatch):
    seen = []
    monkeypatch.setattr(chrome, "OP_BUDGET_S", 24.0)
    t = [1000.0]
    monkeypatch.setattr(chrome.time, "time", lambda: t[0])

    def fake(args):
        seen.append(chrome._left())
        t[0] += 20.0
        seen.append(chrome._left())
        return {"summary": "ok"}

    wrapped = chrome._budgeted(fake)
    assert wrapped({}) == {"summary": "ok"}
    assert seen == [22.5, 2.5]
    t[0] += 100.0
    wrapped({})
    assert seen[2] == 22.5  # every op starts its own budget
    assert all(fn.__name__.startswith("op_") for fn in chrome.OPS.values())


def test_the_folder_chooser_is_answered_from_the_keyboard(monkeypatch):
    keys = []
    windows = [{1, 2}, {1, 2, 3}, {1, 2, 3}, {1, 2}]
    monkeypatch.setattr(chrome, "xkeys", lambda k: keys.append("+".join(k)))
    monkeypatch.setattr(chrome, "xtype", lambda s: keys.append("type:" + s))
    monkeypatch.setattr(chrome, "_x_windows", lambda: windows.pop(0) if len(windows) > 1 else windows[0])
    monkeypatch.setattr(chrome, "_activate_window", lambda wid: keys.append("activate:%d" % wid))
    monkeypatch.setattr(chrome.time, "sleep", lambda s: None)
    chrome._answer_folder_dialog("/home/user/Desktop/helloExtension", before={1, 2})
    assert keys[:9] == ["activate:3", "alt+Home", "ctrl+l", "ctrl+a", "type:/home", "type:/user", "type:/Desktop",
                        "type:/helloExtension", "type:/"]
    assert keys[9] == "Return"
    assert "alt+o" in keys  # the chooser was still up after Enter: the Open button
    keys.clear()
    windows[:] = [{1, 2, 3}, {1, 2}]
    chrome._answer_folder_dialog("/tmp/x/", before={1, 2})
    assert keys == ["activate:3", "alt+Home", "ctrl+l", "ctrl+a", "type:/tmp", "type:/x", "type:/", "Return"]


# == loop 2: the browsing tools measured: generic settings oracles and the live-web tasks ported to the sites
PORTS = COV["site_ports"]["ports"]
SITE_HOSTS = {"supplier": "supplier.test", "crm": "crm.test", "intranet": "intranet.test", "travel": "travel.test"}


def _check_fields(step):
    if step["tool"] == "chrome_fill_form":
        for f in step["args"]["fields"]:
            assert set(f) <= {"field", "value", "occurrence"} and f["field"] and isinstance(f["value"], str), step


def test_generic_settings_oracles_use_no_settings_tool():
    generic = [t for t in CHROME_TASKS if t.get("generic_oracle")]
    assert len(generic) >= 2
    for t in generic:
        assert t["status"] == "solvable", t["id"]
        assert any(s["tool"] == "chrome_change_setting" for s in t["oracle"]), t["id"]
        for step in t["generic_oracle"]:
            assert step["tool"] in ("chrome_open_url", "chrome_click", "chrome_fill_form", "chrome_scroll"), step
            _check_args(step["tool"], step.get("args", {}))
            _check_fields(step)
        assert t["generic_oracle"][0]["args"]["url"].startswith("chrome://settings/")


def test_site_ports_come_from_excluded_tasks_and_use_only_existing_tools():
    by_id = dict((t["id"], t) for t in CHROME_TASKS)
    assert len(PORTS) >= 10 and len(set(p["id"] for p in PORTS)) == len(PORTS)
    for p in PORTS:
        src = by_id[p["ported_from"]]
        assert src["status"] == "excluded_network" and src["site_port"] == p["id"], p["id"]
        assert re.match(r"^web:(supplier|crm|intranet|travel)/[a-z0-9-]+$", p["id"]) and p["id"].split("/")[0][4:] == p["site"]
        assert p["start_url"].startswith("http://%s/" % SITE_HOSTS[p["site"]]), p["id"]
        assert p["instruction"] and p["change"] and p["osworld_instruction"] and p["osworld_checker"], p["id"]
        assert ("evaluator" in p) != ("site_check" in p), p["id"]  # exactly one check
        for step in p["oracle"]:
            assert step["tool"] in BY_NAME and step["tool"] != "chrome_change_setting", (p["id"], step)
            _check_args(step["tool"], step.get("args", {}))
            _check_fields(step)
            if step["tool"] == "chrome_open_url":
                assert "__state" not in step["args"]["url"]
    linked = [t for t in CHROME_TASKS if t.get("site_port")]
    assert sorted(t["id"] for t in linked) == sorted(p["ported_from"] for p in PORTS)


def test_site_port_checks_are_osworld_metrics_on_what_chrome_shows():
    import importlib.util
    metrics_dir = OSWORLD / "desktop_env" / "evaluators" / "metrics"
    if not metrics_dir.is_dir():
        pytest.skip("OSWorld's metrics are not here")
    defined = set()
    for f in metrics_dir.glob("*.py"):
        defined |= set(re.findall(r"^def ([a-z_]+)\(", f.read_text(errors="replace"), re.M))
    for p in PORTS:
        ev = p.get("evaluator")
        if not ev:
            assert p["site_check"]["kind"] == "site_state" and p["site_check"]["site"] == p["site"]
            continue
        funcs = ev["func"] if isinstance(ev["func"], list) else [ev["func"]]
        results = ev["result"] if isinstance(ev["result"], list) else [ev["result"]]
        assert len(funcs) == len(results)
        for f, r in zip(funcs, results):
            assert f in defined, (p["id"], f)
            assert r["type"] in ("active_tab_url_parse", "active_url_from_accessTree", "active_tab_url_and_body_text")
        # an address check alone is not enough; one condition reads what the page shows
        assert any(r["type"] == "active_tab_url_and_body_text" for r in results), p["id"]
        assert p.get("page_check"), p["id"]
        for f, r, x in zip(funcs, results, ev["expected"] if isinstance(ev["expected"], list) else [ev["expected"]]):
            if r["type"] == "active_tab_url_and_body_text":
                assert f == "check_url_and_content_include" and x["rules"].get("body_must_include"), p["id"]


def test_site_ports_summary_and_tool_use_match():
    s = COV["site_ports"]["summary"]
    assert s["ports"] == len(PORTS)
    assert s["live_passed"] == sum(1 for p in PORTS if p.get("verified") == "live_passed")
    assert s["start_page_fails"] == sum(1 for p in PORTS if (p.get("live") or {}).get("score_without_oracle") == 0.0)
    for p in PORTS:
        lv = p.get("live") or {}
        if "passed" in lv:
            assert p["verified"] == ("live_passed" if lv["passed"] else "live_failed")
            assert re.match(r"^2026-\d\d-\d\d \d\d:\d\d:\d\d$", lv["at"])
    calls = COV["tool_use"]["calls"]
    ACT = [n for n in BY_NAME if n != "chrome_properties"]  # the read-only tool has no measured use
    assert set(calls) == set(ACT)
    for name in ("chrome_click", "chrome_fill_form", "chrome_scroll"):  # the browsing tools have measured tasks
        assert calls[name] > 0, name
    assert COV["tool_use"]["unused"] == [n for n in ACT if not calls[n]]


def test_site_port_checks_lint_as_scenario_parts():
    """Loop 3: a port's check drops into a scenario stage as a by: osworld part or a site_state part."""
    from computeruseworld.scoring.osworld import lint_osworld
    for p in PORTS:
        if p.get("evaluator"):
            assert lint_osworld(dict(p["evaluator"], by="osworld")) == [], p["id"]
