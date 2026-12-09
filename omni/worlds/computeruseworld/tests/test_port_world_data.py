# the harness's world data for the validation port (seed table, task, sidecar, copies) and the world's runtime config load through the harness
"""``scripts/make_port_world_data.py`` and ``config/world.yaml``'s runtime sections (INT, 2026-10-19).

Plain version: the harness reads a seed table, a task entry and a sidecar for the one scenario that runs today, the
validation port. These tests check the files are current (a stale pin would fail the call at load), that the
harness loads the call from them, and that what the user sees and hears matches SheetsWorld's task 1.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

WORLD = Path(__file__).resolve().parents[1]
SHEETS = WORLD.parent / "sheetsworld"
HARNESS = WORLD.parent.parent / "harness"
requires_sheets = pytest.mark.skipif(not (SHEETS / "data/world/seeds.json").is_file(), reason="SheetsWorld absent")


@requires_sheets
def test_the_port_world_data_is_current():
    r = subprocess.run([sys.executable, "-s", str(WORLD / "scripts/make_port_world_data.py"), "--check"],
                       capture_output=True, text=True, cwd=str(HARNESS))
    assert r.returncode == 0, r.stdout + r.stderr


@requires_sheets
def test_the_pop_ups_and_the_start_are_sheetsworld_task_1s():
    seeds = json.loads((WORLD / "data/world/seeds.json").read_text())["seeds"]
    rec = seeds["100"]
    s1 = json.loads((SHEETS / "data/world/seeds.json").read_text())["seeds"]["1"]
    for k in ("title", "body", "persist_s"):
        assert rec["notification_text"][k] == s1["notification_text"][k]
        assert rec["distractor_notification"][k] == s1["distractor_notification"][k]
    assert rec["input_sha256"] == s1["input_sha256"] and rec["gold_sha256"] == s1["gold_sha256"]
    assert rec["regions"]["pt:chart_spot"]["resolve"] == {"op": "calc.locate",
                                                          "args": {"anchor": {"cell": "J16", "aim_x": 0.5, "aim_y": 0.5}}}
    side = json.loads((WORLD / "data/scenarios/port_sheets_task1/sidecar.json").read_text())
    cw = side["calcworld"]
    assert cw["notification"]["show_argv"][1] == cw["distractor_notification"]["show_argv"][1] == "/home/user/.cuw/notify.py"
    assert cw["notify_script"]["sha256"] == hashlib.sha256((WORLD / "src/vm/notify.py").read_bytes()).hexdigest()
    assert "calc_ops" not in cw and cw["app_ops"]["table_sha256"]
    prov = json.loads((WORLD / "data/world/PROVENANCE.json").read_text())["copies"]
    for dst, p in prov.items():
        assert hashlib.sha256((WORLD / dst).read_bytes()).hexdigest() == p["sha256"]


def test_bridge_args_give_focus_window_the_scenario_apps_aliases():
    from computeruseworld.apps import registry

    got = registry.bridge_args({"apps": ["calc"]})
    assert set(got) == {"focus_window"} and got["focus_window"]["aliases"]
    assert all(set(v) == {"title_match", "wm_class"} for v in got["focus_window"]["aliases"].values())
    json.dumps(got)  # plain JSON, as the harness requires
    with pytest.raises(registry.RegistryError):
        registry.bridge_args({})


@requires_sheets
def test_the_harness_loads_the_port_call():
    pytest.importorskip("tau2")
    from tau2.desktop.call import open_call
    from tau2.domains.calc import environment as env
    from tau2.domains.calc.config import load_calc_config

    call = open_call(WORLD, "port_sheets_task1", ["zoom=true"])
    cfg = load_calc_config(call, [], env={})
    assert cfg.calc.apparatus.notify.script_vm_path == "/home/user/.cuw/notify.py"
    # the caps are the project's to set and change (75 USD then, 330 USD and 360 runs on 2026-10-21): the call carries
    # world.yaml's values, whatever they are today
    assert cfg.calc.budget.ledger_cap_usd > 0 and getattr(cfg.calc.budget, "ledger_cap_runs", 1) >= 1
    assert cfg.calc.user.tts.model == "eleven_v3" and cfg.calc.prices.tts.per_kchar_usd == 0.10  # task 1's voice
    assert call.app_ops() is not None and call.label == "video_zoom"
    names = {t["name"] for t in call.tools.agent}
    # 13 before 2026-10-21, plus calc_properties and the shared explore_files
    assert len(names) == 15 and {"zoom", "focus_window", "cancel_pending", "calc_write_range", "calc_properties", "explore_files"} <= names
    assert call.section("screen_user")["popups"]["min_gap_s"] == 10.0
    # the single-app scenarios are kind: port too since 2026-10-21, so the port task is one of several
    assert "cuw_port__100" in [t.id for t in env.get_tasks(call=call)]
