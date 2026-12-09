# ComputerUseWorld test session: the world package is importable, no key file is read, shared fixtures
"""Every test runs with the world activated (``import computeruseworld`` is ``src/``) and a desktop call of the world
active, as SheetsWorld's conftest does. No scenario is opened by default: tests that need one open their own.

Shared fixtures (the owner owns them; other owners add their own next to their tests):

- ``world_root``: the real world folder.
- ``mini_world``: a throwaway world in ``tmp_path``: the real ``config/world.yaml``, ``config/apps.yaml`` and world
 tools, plus ``tests/fixtures/mini_world`` (fake calc and thunderbird tools files and one complete, valid scenario,
 ``pro_multi_1``, with its input file and mail seed). Tests change it freely.
- ``live_slot``: the one switch for live tests: ``CUW_LIVE_SLOT=<n>`` names a slot of B09's
 shared pool (docs/VM.md section 2) on the current image; ``CUW_LIVE_OWNER`` (default ``b01``) is the owner the
 tests boot it as, and must be the slot's holder, since a fresh boot replaces what is there. Unset: every live test
 skips. ``live_session`` is a ``VMSession`` on that slot that is left running at the end (the holder brings it
 down with ``scripts/vm_down.sh``). No live test is billed: the VM is local.
"""

import os
import shutil
import sys
from pathlib import Path

import pytest

os.environ["DWO_KEY_FILE"] = ""  # tau2.worlds.load_api_key: disabled, so no test reads a key file
os.environ["CALC_ENV_FILE"] = ""  # the harness's load_calc_env: disabled likewise

from tau2.desktop.call import activate_call, open_call  # noqa: E402
from tau2.worlds import activate  # noqa: E402

WORLD = Path(__file__).resolve().parents[1]
collect_ignore = ["fixtures"]  # probe inputs: descending into them would import fixtures/code_checks/conftest.py as "conftest"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
DEFAULT_CALL = open_call(WORLD)
activate(DEFAULT_CALL.world)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # test helper modules next to the tests


@pytest.fixture(autouse=True)
def _active_call():
    """Every test starts with this world's call active and the world's default settings."""
    prev = activate_call(DEFAULT_CALL)
    yield
    activate_call(prev)


@pytest.fixture
def world_root():
    return WORLD


@pytest.fixture
def mini_world(tmp_path):
    root = tmp_path / "world"
    (root / "config").mkdir(parents=True)
    for f in ("config/world.yaml", "config/apps.yaml"):
        shutil.copy(WORLD / f, root / f)
    for d in ("tools/shared/agent", "tools/audio_visual/agent"):
        shutil.copytree(WORLD / d, root / d)
    shutil.copytree(FIXTURES / "mini_world", root, dirs_exist_ok=True)
    return root


@pytest.fixture(scope="session")
def live_slot():
    v = os.environ.get("CUW_LIVE_SLOT", "").strip()
    if not v:
        pytest.skip("live test: set CUW_LIVE_SLOT=<slot> (a B09 pool slot you hold, docs/VM.md section 2)")
    if not v.isdigit():
        pytest.fail(f"CUW_LIVE_SLOT must be a slot number, got {v!r}")
    return int(v)


@pytest.fixture(scope="session")
def live_session(live_slot):
    sys.path.insert(0, str(WORLD / "src" / "vm" / "setup"))
    from session import VMSession

    return VMSession(live_slot, owner=os.environ.get("CUW_LIVE_OWNER", "b01"), keep=True)
