# checks of tools/apps/vscode/agent/tools.json and data/apps/coverage_vscode.json (the shared checks live in test_os_tools_and_coverage.py)
import importlib.util
import os
import sys

_spec = importlib.util.spec_from_file_location(
    "b06_tool_checks", os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_os_tools_and_coverage.py"))
checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checks)
if checks.APP_OPS not in sys.path:
    sys.path.insert(0, checks.APP_OPS)


def test_vscode_tools_file():
    import vscode
    checks.check_tools("vscode", vscode)


def test_vscode_coverage_oracles_match_tools():
    import vscode
    tools = checks.check_tools("vscode", vscode)
    cov = checks.check_coverage("vscode", "vs_code", tools)
    assert cov["summary"]["solvable_fraction_of_feasible"] >= 0.8


def test_ide_multi_tool_count_fits_the_budget():
    """Contract section 6: a scenario's tool set aims for at most 20 (never above 24); an ide_multi
 scenario gets the world's shared tools plus both apps' tools."""
    n = len(checks.load_tools("vscode")["tools"]) + len(checks.load_tools("os")["tools"])
    assert n + 3 <= 22  # focus_window, cancel_pending, zoom; 20 plus the two read-only properties tools (vscode_properties, os_properties)
