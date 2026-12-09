# the original Midtown world's test setup: the world is activated, no key file is read
"""the original Midtown world's test setup: the world is activated (import pedestrianworld); no key file is read."""
import os
from pathlib import Path

import pytest

from tau2.worlds import activate, load_world

os.environ["DWO_KEY_FILE"] = ""  # tau2.worlds.load_api_key: disabled, so no test reads a key file
os.environ["CALC_ENV_FILE"] = ""  # the harness's load_calc_env: disabled likewise

WORLD_ROOT = Path(__file__).resolve().parents[1]
WORLD = load_world(WORLD_ROOT)
activate(WORLD)


@pytest.fixture(scope="session")
def world():
    return WORLD
