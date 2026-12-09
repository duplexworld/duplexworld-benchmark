# live replay of the vscode coverage oracles (data/apps/coverage_vscode.json), scored by OSWorld's own checkers; opt in with CUW_B06_LIVE=1
"""Live oracle replay for VS Code. The engine is in test_os_oracle_live.py; see its docstring."""
import importlib.util
import os

import pytest

_spec = importlib.util.spec_from_file_location(
    "b06_live_engine", os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_os_oracle_live.py"))
engine = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(engine)


@engine.live
@pytest.mark.parametrize("task", engine.coverage_tasks("vscode"), ids=lambda t: t["id"][:8])
def test_vscode_oracle_passes_osworld_checker(task):
    rec = engine.replay("vscode", "vs_code", task)
    if rec["score"] is None:
        pytest.skip(rec["details"])
    assert rec["score"] == 1.0, rec["details"]


@engine.live
@pytest.mark.parametrize("task", engine.coverage_tasks("vscode", multi=True), ids=lambda t: t["id"][:8])
def test_vscode_multi_apps_oracle_passes_osworld_checker(task):
    rec = engine.replay("vscode", "multi_apps", task)
    if rec["score"] is None:
        pytest.skip(rec["details"])
    assert rec["score"] == 1.0, rec["details"]
