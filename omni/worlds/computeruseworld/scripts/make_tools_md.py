#!/usr/bin/env python3
# compile docs/TOOLS.md, the per-app tool breakdown, from the tools files and each owner's notes
"""Write docs/TOOLS.md (the project's D0 question: which tools does each app get, and what real MCP server or API is
each modelled on). Everything comes from files, so the page never drifts from what the agent actually gets:

- tools/shared/agent/tools.json and tools/audio_visual/agent/tools.json: the world tools
- tools/apps/<app>/agent/tools.json: each app's tools (its backend owner)
- tools/apps/<app>/notes.yaml (optional, the owner's): what the set is modelled on, per tool too::

 # <app> tool notes for docs/TOOLS.md
 modelled_on: <one line: the real MCP servers or app APIs the set follows>
 coverage_case: <optional: why this app needs more than 8 tools (Calc only)>
 tools:
 <tool name>: <the real tool or API call it mirrors, one line>

 front: # optional: whether each tool brings a window to the front
 plain: <what "never" means for this app>
 <tool name>: never | sometimes: <when> | always: <why>

- data/apps/coverage_<app>.json (optional, the owner's): OSWorld's form {"summary": {"tasks": n, "solvable_by_oracle":
 m, "live_passed": k, "vm_passed": v,...}, "tasks": [{"oracle": [...]},...]}; a benchmark other than OSWorld names
 itself in "source" (with "summary.strict_first", its strictest live line); our own ideas use {"summary": {"ideas":
 n, "solvable": m}}. Optional blocks: multi_apps_summary, summary_multi_apps, multi_apps, studio_ideas, site_ports,
 tool_use or tool_uses (calls per tool). Tool uses are the owner's counts when given, else the calls in the oracles.
- config/apps.yaml: product, version, family, owner, live control and the E2 survey line (shown until notes exist)
- config/scenarios/*.yaml: each scenario's apps, for the per-scenario tool counts (the probe's six, the listed
 extras and the ports; a draft in progress is not counted)

It also prints tool-description lint (src/prompts/tool_style.py, docs/the prompt style rules) for every
tools file, as warnings: the page lists the tools, the lint says how their texts read.

 $PY ../worlds/computeruseworld/scripts/make_tools_md.py # write docs/TOOLS.md
 $PY ../worlds/computeruseworld/scripts/make_tools_md.py --check # exit 1 if it is stale
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

import yaml

os.environ.setdefault("LOGURU_LEVEL", "ERROR")
WORLD = Path(__file__).resolve().parents[1]
OUT = WORLD / "docs" / "TOOLS.md"
NOTE_KEYS = {"modelled_on", "coverage_case", "tools", "front"}


def _rule(columns: int) -> str:
    """A Markdown table's rule line."""
    return "|" + ("-" * 3 + "|") * columns


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "/")


def product(app) -> str:
    """The product with its version in the VM: "LibreOffice Calc 7.3.7.2", "GNOME desktop: ... (GNOME Shell 42.9)"."""
    v = _cell(app.version)
    return f"{_cell(app.product)} {v}" if v[:1].isdigit() else f"{_cell(app.product)} ({v})"


def purpose(description: str) -> str:
    """The description's first sentence, without the background boilerplate."""
    first = re.split(r"(?<=[.!?])\s", description.strip(), maxsplit=1)[0]
    return _cell(first)


def arguments(tool: dict) -> str:
    props = tool["parameters"]["properties"]
    req = set(tool["parameters"]["required"])
    if not props:
        return "none"
    return ", ".join(f"`{k}`" if k in req else f"`{k}` (optional)" for k in props)


def read_notes(root: Path, app: str, warn: list) -> dict:
    f = root / "tools" / "apps" / app / "notes.yaml"
    if not f.is_file():
        return {}
    try:
        doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        warn.append(f"{f}: not valid YAML ({e}); ignored")
        return {}
    if not isinstance(doc, dict):
        warn.append(f"{f}: not a mapping; ignored")
        return {}
    unknown = set(doc) - NOTE_KEYS
    if unknown:
        warn.append(f"{f}: unknown keys {sorted(unknown)} (known: {sorted(NOTE_KEYS)})")
    return doc


def load_coverage(root: Path, app: str, warn: list) -> dict:
    f = root / "data" / "apps" / f"coverage_{app}.json"
    if not f.is_file():
        return {}
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
    except ValueError as e:
        warn.append(f"{f}: not valid JSON ({e})")
        return {"_unreadable": True}
    return c if isinstance(c, dict) else {"_unreadable": True}


def _pct(m, n) -> str:
    return f"{100.0 * (m or 0) / n:.0f}%" if n else "?"


def read_coverage(root: Path, app: str, warn: list, c: dict | None = None) -> str:
    """One line: what the app's tools can do, against what benchmark, and the strictest live result. OSWorld numbers
 are labelled OSWorld; another benchmark names itself; our own ideas say so."""
    c = load_coverage(root, app, warn) if c is None else c
    if not c:
        return "not measured yet"
    if c.get("_unreadable"):
        return "unreadable"
    s = c.get("summary")
    if isinstance(s, dict) and isinstance(s.get("strict_first"), str):   # another benchmark, its strictest line
        return _cell(s["strict_first"]) + ("" if "osworld" in str(c.get("source", "")).lower()[:10] else
                                           " (not OSWorld: " + _cell(str(c.get("source", "")).split("(")[0]) + ")")
    if isinstance(s, dict) and isinstance(s.get("ideas"), int):          # our own task ideas
        out = (f"own task ideas, not an external benchmark: {s.get('solvable', 0)} of {s['ideas']} have a tool-call "
               f"oracle ({_pct(s.get('solvable'), s['ideas'])})")
        if isinstance(s.get("live_passed"), int):
            out += f", {s['live_passed']} passed live"
        return out
    if isinstance(s, dict) and isinstance(s.get("tasks"), int) and s["tasks"] > 0:   # OSWorld's form
        n, m = s["tasks"], s.get("solvable_by_oracle") or 0
        dom = c.get("osworld_domain") or app
        out = f"{m} of {n} OSWorld {dom} tasks have a tool-call oracle ({_pct(m, n)})"
        if isinstance(s.get("yes_as_asked"), int):   # the owner's judgement of how
            out += f", {s['yes_as_asked']} done as the task asks" + (
                f" and {s['yes_by_workaround']} by a workaround" if s.get("yes_by_workaround") else "")
        why = []
        if s.get("infeasible"):
            why.append(f"{s['infeasible']} infeasible by OSWorld")
        if s.get("excluded_network"):
            why.append(f"{s['excluded_network']} need the live web (D5)")
        if why:
            out += " (" + ", ".join(why) + ")"
        live, ran = s.get("live_passed"), (s.get("live_passed") or 0) + (s.get("live_failed") or 0)
        if isinstance(s.get("vm_passed"), int):
            out += f"; {s['vm_passed']} of {m} pass OSWorld's checker on the ComputerUseWorld VM"
        elif isinstance(live, int):
            out += f"; {live} of {ran} replayed live pass OSWorld's checker" if ran else "; none replayed live yet"
            if s.get("live_not_run"):
                out += f" ({s['live_not_run']} not replayed)"
        return out
    n, m = c.get("osworld_tasks"), c.get("solved")
    if isinstance(n, int) and isinstance(m, int) and n > 0:
        return f"{m} of {n} OSWorld {app} tasks solved by a tool-call oracle ({_pct(m, n)})"
    if isinstance(s, str):
        return _cell(s)
    return f"see data/apps/coverage_{app}.json"


def coverage_extras(c: dict, app: str) -> list[str]:
    """Lines beyond the app's own tasks: OSWorld multi_apps, ports of live-web tasks, our ideas for unused tools."""
    out = []
    m = c.get("multi_apps_summary")
    if isinstance(m, dict) and "tasks_with_a_thunderbird_part" in m:
        out.append(f"OSWorld multi_apps tasks with a {app} part: {m['tasks_with_a_thunderbird_part']}; "
                   f"{m.get('solvable', 0)} solvable whole, {m.get('thunderbird_part_solvable', 0)} {app} parts "
                   f"solvable, {m.get('blocked_by_d5_or_drive', 0)} blocked by D5 or Google Drive, "
                   f"{m.get('unlocked_by_open_file', 0)} unlocked by the world tool open_file")
    elif isinstance(m, dict) and isinstance(m.get("tasks"), int):
        line = (f"OSWorld multi_apps tasks ({_cell(m.get('scope', 'this family'))}): {m.get('solvable_by_oracle', 0)} "
                f"of {m['tasks']} have a tool-call oracle")
        if isinstance(m.get("vm_passed"), int):
            line += f", {m['vm_passed']} pass OSWorld's checker on the ComputerUseWorld VM"
        out.append(line)
    m = c.get("summary_multi_apps")
    if isinstance(m, dict) and isinstance(m.get("tasks"), int):
        out.append(f"OSWorld multi_apps tasks that list {app}: {m['tasks']}; {m.get('excluded_network', 0)} need the "
                   f"live web (D5), {m.get('solvable_by_oracle', 0)} solvable whole, {m.get('live_passed', 0)} passed "
                   f"live whole, {m.get('chrome_part_live_passed', m.get('part_live_passed', 0))} {app} parts passed "
                   f"live")
    m = c.get("multi_apps")
    if isinstance(m, dict) and isinstance((m.get("summary") or {}).get("tasks"), int):
        out.append(f"OSWorld multi_apps tasks that name {app}: {m['summary']['tasks']}; {app}'s part has a tool-call "
                   f"oracle in {m['summary'].get('app_part_solvable', 0)} (written, not replayed)")
    m = (c.get("site_ports") or {}).get("summary")
    if isinstance(m, dict) and isinstance(m.get("ports"), int):
        out.append(f"OSWorld live-web tasks ported to the local sites: {m['ports']} of "
                   f"{m.get('of_excluded_network', '?')}, {m.get('live_passed', 0)} passed live")
    o = c.get("outside") if isinstance(c.get("outside"), dict) else {}
    m = o.get("summary")
    if isinstance(m, dict) and isinstance(m.get("tasks"), int):   # tasks from the app's own documentation
        src = _cell(str(o.get("source", "the app's documentation")).split("(")[0]).rstrip(" ,;:")
        line = (f"outside our own ideas, {src}: {m.get('solvable', 0)} of {m['tasks']} tasks have a tool-call "
                f"oracle ({_pct(m.get('solvable'), m['tasks'])})")
        asked = next((m[k] for k in ("solvable_as_asked", "as_asked", "yes_as_asked") if isinstance(m.get(k), int)), None)
        if asked is not None:
            line += f", {asked} done as the task asks"
        else:
            line += ", as-asked not judged yet (workarounds count as solved)"
        if m.get("missing_families"):
            line += "; missing: " + ", ".join(_cell(x) for x in m["missing_families"])
        out.append(line)
    m = (c.get("studio_ideas") or {}).get("summary")
    if isinstance(m, dict) and isinstance(m.get("ideas"), int):
        out.append(f"own ideas for the tools OSWorld never uses (not an external benchmark): {m['ideas']}, "
                   f"{m.get('live_passed', 0)} passed live")
    return out


def tool_uses(c: dict) -> dict[str, int]:
    """Calls of each tool across the coverage oracles: the owner's counts when the file gives them (tool_use.calls,
 or tool_uses summed over its sources), else counted in every oracle of the file."""
    tu = c.get("tool_use")
    if isinstance(tu, dict) and isinstance(tu.get("calls"), dict):
        return {k: int(v) for k, v in tu["calls"].items()}
    tu = c.get("tool_uses")
    if isinstance(tu, dict):
        return {k: (sum(int(x) for x in v.values()) if isinstance(v, dict) else int(v)) for k, v in tu.items()}
    counts: dict[str, int] = {}

    def walk(tasks):
        for t in tasks or []:
            for call in (t.get("oracle") or []) if isinstance(t, dict) else []:
                if isinstance(call, dict) and isinstance(call.get("tool"), str):
                    counts[call["tool"]] = counts.get(call["tool"], 0) + 1

    walk(c.get("tasks") if isinstance(c.get("tasks"), list) else [])
    for k in ("multi_apps", "studio_ideas"):
        if isinstance(c.get(k), dict):
            walk(c[k].get("tasks"))
    return counts


def counted_scenarios(root: Path, paths) -> list:
    """The scenario files the page counts: the probe's six (``<cell>_1``), the extras world.yaml lists and the
 validation ports. Any other file in config/scenarios is a draft in progress, and the project's page does not move
 when a draft lands."""
    from computeruseworld.apps import registry as reg
    from computeruseworld.scenario.schema import PER_CELL, cell_of, extras_of, is_port

    extras = extras_of(reg.load_world_config(root))
    out = []
    for p in paths:
        c = cell_of(p.stem)
        if (c and c[1] == PER_CELL) or p.stem in extras:
            out.append(p)
            continue
        try:
            if is_port(yaml.safe_load(p.read_text(encoding="utf-8"))):
                out.append(p)
        except yaml.YAMLError:
            pass
    return out


def scenario_uses(paths) -> dict[str, int]:
    """Calls of each tool in the scenarios' oracles (stages and the useful pop-ups' payoffs)."""
    counts: dict[str, int] = {}
    for p in paths:
        try:
            doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            continue
        calls = [c for st in doc.get("stages") or [] for c in (st.get("oracle") or [])]
        calls += [c for pu in doc.get("popups") or [] for c in (pu.get("payoff_oracle") or [])]
        for call in calls:
            if isinstance(call, dict) and isinstance(call.get("tool"), str):
                counts[call["tool"]] = counts.get(call["tool"], 0) + 1
    return counts


# Whether a tool brings a window to the front, for apps whose owner stated it in a build log rather than in
# notes.yaml (an owner's notes.yaml "front" map always wins). Each line cites its source.
FRONT_FROM_LOGS = {
    "chrome": ("B04, docs/build_log/loop2/B04.md: Chrome comes to the front only for chrome_click when it answers a "
               "page's dialog box, chrome_tab reopen_closed, and chrome_change_setting for Download location, Load "
               "unpacked and Remove extension; every other call works behind other windows"),
    "thunderbird": ("B05, docs/build_log/loop2/B05.md: show, and compose or edit_draft that leave a message window "
                    "open, bring that window to the front; no other mail tool changes the window in front"),
}


FRONT_SAID = re.compile(r"\b(?:comes?|brings?|brought) (?:\w+ )?to the front\b")   # a tool's text that says so


def render(root: Path = WORLD) -> tuple[str, list[str]]:
    from tau2.worlds import activate, load_world

    activate(load_world(WORLD))
    from computeruseworld.apps import registry as reg
    from computeruseworld.scenario.schema import style_problems
    from computeruseworld.scenario.validate import no_inverse_rules, scenario_paths

    warn: list[str] = []
    apps = reg.load_apps(root)
    settings = reg.max_settings(root)
    world_tools, world_sources, w = reg.world_tools(settings, root)
    warn += w
    rules = reg.world_tool_rules(root)
    lim = reg.tool_limits(root)
    paths = counted_scenarios(root, scenario_paths(root))
    in_scenarios = scenario_uses(paths)
    per_app: dict = {}
    cover: dict = {}
    for app_id in apps:
        try:
            per_app[app_id] = reg.app_tools(app_id, root)
        except reg.RegistryError as e:
            per_app[app_id] = None
            warn.append(f"{app_id}: tools file refused: {e}")
        cover[app_id] = load_coverage(root, app_id, warn)

    L: list[str] = []
    L.append("# ComputerUseWorld tools")
    L.append("")
    L.append("<!-- generated by scripts/make_tools_md.py from the tools files and the owners' notes; do not edit "
             "by hand -->")
    L.append("")
    L.append("**In plain words.** The assistant never clicks or types on the screen. Each app gives it a small set "
             "of named actions, modelled on the real MCP servers and app APIs for that app (an MCP server is a "
             "program that offers an app's actions as tools), with their reading tools removed except one read-only properties tool per app, so the assistant "
             "must read the screen. It sees the screen as video and acts only through these tools, and a tool "
             "answers with a receipt (done, and a short id), never with what is on the screen.")
    L.append("")
    L.append("**One line to say out loud:** every app gets five to eight tools modelled on real MCP servers, minus "
             "their reading tools, plus one properties tool; the assistant acts only through them and has to read everything else off the "
             "screen.")
    L.append("")
    L.append("Background means the assistant can keep talking while the action runs and the result arrives later. "
             "\"Modelled on\" names the real MCP server or app API each tool follows. \"Front\" says whether the "
             "tool brings a window to the front (a tool otherwise acts on its target whether or not its window is "
             "in front). \"Uses\" counts the tool's calls in the owner's coverage oracles, then in the scenarios' "
             "oracles: a tool with 0 coverage uses is justified only by our own scenarios or ideas.")
    L.append("")

    # totals
    L.append("## Totals")
    L.append("")
    L.append("| app | family | product (the version in the VM) | owner | tools | background | live control | coverage |")
    L.append(_rule(8))
    total = 0
    for app_id, app in apps.items():
        tools = per_app.get(app_id)
        if tools is None:
            n, bg = "no file yet", ""
        else:
            n, bg = str(len(tools)), str(sum(1 for t in tools if t["background"]))
            total += len(tools)
        L.append(f"| `{app_id}` | {app.family} | {product(app)} | {app.owner} | {n} | {bg} | "
                 f"{_cell(app.control)} | {read_coverage(root, app_id, warn, cover[app_id])} |")
    L.append(f"| world | all | {', '.join(t['name'] for t in world_tools)} | the owner | {len(world_tools)} | "
             f"{sum(1 for t in world_tools if t['background'])} | the window manager, the desktop, the harness | |")
    have = [a for a, t in per_app.items() if t is not None]
    L.append("")
    L.append(f"{total} app tools across {len(have)} of {len(apps)} apps with a tools file, plus "
             f"{len(world_tools)} world tools. A scenario's agent gets the world tools that fit it plus each of its "
             f"apps' tools: at most {lim['warn_above']} is the aim, {_refuse_words(lim, 'is refused')}.")
    L.append("")

    # world tools
    L.append("## World tools")
    L.append("")
    L.append("| tool | purpose | arguments | background | who gets it | runs | modelled on |")
    L.append(_rule(7))
    world_model = {"focus_window": "OSWorld's activate_window (wmctrl), the taskbar click",
                   "open_file": "gnome-mcp-server's open_file (bilelmoussaoui, src/tools/open_file.rs: the file in its "
                                "default app); the file manager's double-click",
                   "explore_files": "the MCP filesystem server's list_directory and search_files, and a terminal's "
                                    "ls and find, as a read-only allowlisted shell (front: never)",
                   "cancel_pending": "SheetsWorld's cancel_pending (the harness's own lane)",
                   "zoom": "SheetsWorld's zoom; computer-use agents' zoom action on a screenshot"}
    for t in world_tools:
        op = reg.tool_op(t["name"], root)
        runs = f"VM ({op})" if op else "host (harness)"
        r = rules.get(t["name"])
        if t["name"] == "zoom":
            who = "every call with the zoom setting on"
        elif r:
            who = (f"scenarios with one of {', '.join(r['apps_any'])}" if r.get("apps_any") else "scenarios") + (
                f" and at least {r['min_apps']} apps" if r.get("min_apps", 1) > 1 else "")
        else:
            who = "every call"
        L.append(f"| `{t['name']}` | {purpose(t['description'])} | {arguments(t)} | "
                 f"{'yes' if t['background'] else 'no'} | {who} | {runs} | {world_model.get(t['name'], '')} |")
    L.append("")

    # per app
    for app_id, app in apps.items():
        tools = per_app.get(app_id)
        notes = read_notes(root, app_id, warn)
        c = cover[app_id]
        L.append(f"## `{app_id}`: {product(app)} ({app.family}, {app.owner})")
        L.append("")
        modelled = notes.get("modelled_on")
        if isinstance(modelled, str) and modelled.strip():
            L.append(f"Modelled on: {_cell(modelled)}")
        else:
            L.append(f"Modelled on (survey, E2, until the owner's notes): {_cell(app.survey)}")
        L.append("")
        L.append(f"Live control: {_cell(app.control)}.")
        L.append("")
        L.append(f"Coverage: {read_coverage(root, app_id, warn, c)}.")
        if isinstance(c.get("source"), str):
            L.append(f"Source: {_cell(c['source'])}.")
        for line in coverage_extras(c, app_id):
            L.append(f"Also: {line}.")
        if isinstance(notes.get("coverage_case"), str):
            L.append("")
            L.append(f"Why more than eight tools: {_cell(notes['coverage_case'])}")
        front = notes.get("front") if isinstance(notes.get("front"), dict) else {}
        if not front and app_id in FRONT_FROM_LOGS:
            L.append("")
            L.append(f"Front: {_cell(FRONT_FROM_LOGS[app_id])}.")
        elif isinstance(front.get("plain"), str):
            L.append("")
            L.append(f"Front: {_cell(front['plain'])}")
        L.append("")
        if tools is None:
            L.append(f"No tools file yet (`{app.tools}`).")
            L.append("")
            continue
        names = {t["name"] for t in tools}
        per_tool = notes.get("tools") if isinstance(notes.get("tools"), dict) else {}
        for name in list(per_tool) + [k for k in front if k != "plain"]:
            if name not in names:
                warn.append(f"{app_id} notes name {name!r}, which is not one of its tools")
        uses = tool_uses(c)
        L.append("| tool | purpose | arguments | background | front | uses | modelled on |")
        L.append(_rule(7))
        for t in tools:
            nm = t["name"]
            fr = front.get(nm) if front else None
            said = FRONT_SAID.search(t["description"])
            fr = (_cell(fr) if isinstance(fr, str) else "always, its description says so" if said
                  else "see above" if app_id in FRONT_FROM_LOGS else "not stated")
            u = f"{uses.get(nm, 0) if c else '?'} / {in_scenarios.get(nm, 0)}"
            L.append(f"| `{nm}` | {purpose(t['description'])} | {arguments(t)} | "
                     f"{'yes' if t['background'] else 'no'} | {fr} | {u} | {_cell(per_tool.get(nm, ''))} |")
        L.append("")
        unused = [t["name"] for t in tools if c and not uses.get(t["name"])]
        if unused:
            L.append(f"No coverage oracle uses {', '.join(f'`{n}`' for n in unused)}.")
            L.append("")
        for wmsg in reg.app_count_warnings(app_id, len(tools), root):
            warn.append(wmsg)

    # per scenario
    L.append("## Tool counts per scenario")
    L.append("")
    if not paths:
        L.append("No scenarios yet.")
    else:
        L.append(f"Counted with every tool setting on (zoom), the most an agent of the scenario gets. The aim is at "
                 f"most {lim['warn_above']}; {_refuse_words(lim, 'the validator refuses the scenario')}.")
        L.append("")
        L.append("The extras are the six extra scenarios (world.yaml `defaults.scenario.extras`). "
                 "\"Tools files\" says only that every app of the scenario has its tools file; whether the scenario "
                 "itself is sound is the validator's verdict (`scripts/validate_scenarios.py`).")
        L.append("")
        from computeruseworld.scenario.schema import extras_of
        extras = extras_of(reg.load_world_config(root))
        L.append("Oracle calls are the tool calls of the scenario's three stage oracles, then those plus the useful "
                 "pop-ups' payoffs; no call has a cap on tool calls (CONTRACT.md section 2).")
        L.append("")
        L.append("| scenario | kind | apps | tools | oracle calls | world tools | tools files |")
        L.append(_rule(7))
        for p in paths:
            try:
                doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                kind = "port" if doc.get("kind") == "port" else "extra" if p.stem in extras else "probe"
                ts = reg.compose_toolset(doc.get("apps") or [], settings, root, allow_missing=True)
                status = "all present" if ts.complete else "missing for " + ", ".join(ts.missing)
                if ts.count > lim["warn_above"]:
                    status += f"; above the aim of {lim['warn_above']}"
                wt = [n for n in ts.names if n in {t["name"] for t in world_tools}]
                st = sum(len(x.get("oracle") or []) for x in doc.get("stages") or [] if isinstance(x, dict))
                po = sum(len(x.get("payoff_oracle") or []) for x in doc.get("popups") or [] if isinstance(x, dict))
                calls = f"{st} / {st + po}"
                L.append(f"| `{p.stem}` | {kind} | {', '.join(ts.apps)} | {ts.count} | {calls} | {', '.join(wt)} | "
                         f"{status} |")
            except Exception as e:  # a broken scenario still gets a row
                L.append(f"| `{p.stem}` | ? | ? | ? | ? | ? | {_cell(e)} |")
    L.append("")

    # limits
    L.append("## Limits a reader should know")
    L.append("")
    L.append("- **One reading tool per app, `<app>_properties`.** It mirrors the app's own properties "
             "view (file path and folder, size, counts) and changes nothing; everything else is read off the screen.")
    L.append("- **No other reading tools.** Every precedent named above can read (Chrome DevTools MCP's take_snapshot, "
             "thunderbird-mcp's getMessage, the filesystem server's read_file); ours return receipts only, by the "
             "no spoon-feeding rule, so the assistant reads the screen (video, and zoom when it is on).")
    L.append("- **No sound from the VM reaches the assistant.** It hears only the user; audio work (Audacity, "
             "Shotcut's voice-over) is judged from the waveform on screen.")
    nv = ", ".join(f"`{r['tool']}`" + (" with " + ", ".join(f"{k} {v}" for k, v in r["args"].items())
                                          if r.get("args") else "") for r in no_inverse_rules(root))
    L.append("- **No world undo tool.** A change of mind is reverted with the app's own tools. Some calls have no "
             "inverse tool, so the validator refuses a change of mind (an I1 rubric) whose forward action is one "
             f"of them (world.yaml `defaults.tools.no_inverse`): {nv}. Others are reversible only roughly (a Calc "
             "sort, an Audacity delete or noise reduction, a GIMP crop, a Shotcut split), and no scenario uses them "
             "for one; Shotcut's own Undo list starts afresh at each edit, because each edit reloads the project.")
    L.append("- **Some tools bring a window to the front** (the front column): the user's pointing target can be "
             "covered until the assistant switches back with focus_window.")
    L.append("- **open_file** goes only to scenarios where an office app shares the desk with another app (a file "
             "saved from Chrome or Thunderbird opened in Calc, Writer or Impress); it opens a file only in an app "
             "of the scenario.")
    L.append("")
    L.append("## Sources")
    L.append("")
    L.append("- The tools files (`duplexworld-tools/1`, `harness/tools/README.md`), each checked by the harness's "
             "validator.")
    L.append("- The MCP survey: `docs/computer_use_world/research/E2_action_space.md` sections 3 and 4.3 "
             ".")
    from_logs = [a for a in FRONT_FROM_LOGS if a in apps and not (read_notes(root, a, []).get("front"))]
    L.append("- Each owner's `tools/apps/<app>/notes.yaml` (what the set is modelled on, a line per tool, the front "
             "map) and `data/apps/coverage_<app>.json`" + (
                 f"; the front lines for {', '.join(from_logs)} come from their owners' loop 2 build logs until "
                 f"their notes carry them." if from_logs else "."))
    text = "\n".join(L) + "\n"
    for prob in style_problems(text):
        warn.append(f"docs/TOOLS.md house style: {prob}")
    warn += tool_text_lint(root)
    return text, warn


def tool_text_lint(root: Path) -> list[str]:
    """lint of every tools file's texts (errors and style warnings), or a note when it cannot run."""
    import importlib

    try:
        lint = importlib.import_module("computeruseworld.prompts.tool_style")
    except Exception as e:  # module is work in progress; the page does not depend on it
        return [f"tool lint did not load: {type(e).__name__}: {e}"]
    out = []
    for f in sorted((root / "tools").rglob("tools.json")):
        try:
            errs, warns = lint.file_problems(f)
        except Exception as e:
            out.append(f"tool lint failed on {f}: {type(e).__name__}: {e}")
            continue
        out += [f"tool lint error: {x}" for x in errs] + [f"tool lint: {x}" for x in warns]
    return out


def _refuse_words(lim: dict, what: str) -> str:
    """The refusal limit in words; world.yaml may set it to null (no hard limit)."""
    if lim["refuse_above"] is None:
        return "there is no hard limit"
    return f"above {lim['refuse_above']} {what}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Write docs/TOOLS.md.")
    ap.add_argument("--check", action="store_true", help="do not write; exit 1 when docs/TOOLS.md is stale")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args(argv)
    text, warn = render()
    out = Path(args.out)
    if args.check:
        same = out.is_file() and out.read_text(encoding="utf-8") == text
        print(f"{out}: {'up to date' if same else 'stale: run make_tools_md.py'}")
        rc = 0 if same else 1
    else:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
        rc = 0
    for wmsg in warn:
        print(f"  warning: {wmsg}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
