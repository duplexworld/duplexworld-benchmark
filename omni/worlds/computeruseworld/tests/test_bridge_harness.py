# world side of the harness bridge (src/bridge/harness.py): setup, pop-up plans and point regions for scenario tasks
"""What the harness asks this world for when a scenario runs as a call (docs/HARNESS_BRIDGE.md slices 6, 7, 9).

Plain version: the harness calls three functions of this world: one builds the scenario's desktop on a fresh VM,
one says how each pop-up is delivered, one turns an app's "where is it" answer into a box on the screen. These tests
check them on every scenario, offline (a fake setup executor; no VM, no network, no model). The live runs on cuw
are in build log.
"""

from __future__ import annotations

import inspect

import pytest
import yaml

from computeruseworld.bridge import harness
from tau2.desktop.call import open_call, scenario_ids

WORLD = open_call(harness.WORLD)
SCENARIOS = [s for s in scenario_ids(WORLD.world)]


def _doc(sid: str) -> dict:
    return open_call(harness.WORLD, sid).scenario_doc


def test_the_functions_have_the_harness_s_hook_signatures():
    from tau2.desktop.call import SCENARIO_TASK_HOOKS

    assert set(SCENARIO_TASK_HOOKS) == {"setup", "popups", "region"}
    assert list(inspect.signature(harness.harness_setup).parameters)[:2] == ["doc", "base_url"]
    assert list(inspect.signature(harness.harness_popups).parameters) == ["doc"]
    assert list(inspect.signature(harness.harness_region).parameters)[:2] == ["app", "reply"]


def test_world_yaml_names_these_functions_when_it_names_the_hooks():
    hooks = (yaml.safe_load((harness.WORLD / "config" / "world.yaml").read_text())["desktop"].get("scenario_tasks")
             or {})
    for key, ref in (("setup", "bridge.harness:harness_setup"), ("popups", "bridge.harness:harness_popups"),
                     ("region", "bridge.harness:harness_region")):
        if key in hooks:
            assert hooks[key] == ref


@pytest.mark.parametrize("sid", SCENARIOS)
def test_every_pop_up_of_every_scenario_has_a_plan_the_harness_accepts(sid):
    from tau2.domains.calc.apparatus import Apparatus

    doc = _doc(sid)
    plans = harness.harness_popups(doc)
    assert sorted(plans) == sorted(p["id"] for p in doc.get("popups") or [])
    checked = Apparatus._check_world_plans(plans)  # the apparatus's own checks, as at a call's build
    for pid, plan in checked.items():
        assert plan["show"]["argv"][1] == harness.notify_pin()["vm_path"]
        if plan["via"] == "email":
            assert 30.0 < plan["timeout_s"] <= 120.0
        else:
            assert "timeout_s" not in plan


def test_the_region_reader_takes_both_rectangle_forms_and_hidden_targets():
    assert harness.harness_region("writer", {"visible": True, "rect": [10, 20, 30, 40]})["box_px"] == [10, 20, 40, 60]
    assert harness.harness_region("vscode", {"visible": True, "rect": [10, 20, 30, 40]})["box_px"] == [10, 20, 30, 40]
    got = harness.harness_region("gimp", {"ok": False, "error": {"code": "unavailable", "message": "no image"}})
    assert got["visible"] is False and got["box_px"] is None


class _Client:
    def __init__(self, sha):
        self.sha, self.uploads = sha, []

    def upload(self, local, vm):
        self.uploads.append((local, vm))

    def sha256(self, vm):
        return self.sha


class _Executor:
    def __init__(self, ok, sha):
        self.ok, self.client, self.plans = ok, _Client(sha), []

    def run(self, plan):
        self.plans.append(plan)
        return {"id": plan["id"], "ok": self.ok, "steps": {}}


@pytest.mark.parametrize("sid", SCENARIOS)
def test_setup_plans_every_scenario_and_pins_notify_py(sid):
    ex = _Executor(True, harness.notify_pin()["sha256"])
    rep = harness.harness_setup(_doc(sid), "http://127.0.0.1:1", executor=ex)
    assert rep["ok"] is True and ex.plans[0]["id"] == sid
    assert rep["notify"]["vm_sha256"] == rep["notify"]["sha256"]


