# shared test setup: one `californiaworld` package for every test file, and a skip where the data is not on this machine
"""The tests import this world's code two ways, ``californiaworld.cardrive`` (the world's ``src/`` as a package, as the
harness imports it) and ``californiaworld.config`` (the map and config modules in ``src/californiaworld``). Registering the
package once, with both folders on its path, makes the two work in one pytest run whatever the order of the files.

A test that fails only because a fetched or built file is missing (the open map data, the 3D models, the sound clips,
the built city) is skipped, not failed: those files are set up by SETUP.md and are not in the package."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_drive import activate  # noqa: E402

activate()

NOT_IN_PACKAGE = ("data/open", "data/region", "web/public/models", "web/assets/sounds", "experiments/world", "releases/map2d/map2d_bayarea")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.failed and call.excinfo is not None and call.excinfo.errisinstance(FileNotFoundError):
        if any(p in str(call.excinfo.value) for p in NOT_IN_PACKAGE):
            rep.outcome = "skipped"
            rep.wasxfail = None
            rep.longrepr = (str(item.fspath), item.location[1] or 0, "skipped: needs data that SETUP.md fetches or builds (" + str(call.excinfo.value)[:120] + ")")
