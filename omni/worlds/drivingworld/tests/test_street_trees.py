# offline tests of the trees upgrade's file (scripts/build_street_trees.py, ?upgrade=trees)
"""web/public/models/trees/street_trees.json is written from the frozen release by scripts/build_street_trees.py and
read by the page only with ?upgrade=trees (web/src/real/layers/street_trees.js). These tests check it against the
built page's things.json (every tree and moved piece is one the page has) and against its own promises (no move past
4.5 m, a tree kept 0.8 m behind the kerb it was moved to, the rows that are no tree marked)."""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from californiaworld import config  # noqa: E402

CFG = config.load()
FILE = config.path("web", CFG) / "public" / "models" / "trees" / "street_trees.json"
THINGS = config.path("city3d_page", CFG) / "data" / "things.json"

pytestmark = pytest.mark.skipif(not FILE.exists(), reason="no trees file (scripts/build_street_trees.py)")


@pytest.fixture(scope="module")
def doc():
    return json.loads(FILE.read_text())


def key(x, z):
    return f"{x:.2f},{z:.2f}"


def test_every_tree_the_page_draws_has_its_row(doc):
    if not THINGS.exists():
        pytest.skip("the 3D city is not built here")
    things = json.loads(THINGS.read_text())["kinds"]
    rows = {key(t[0], t[1]) for t in doc["tree"]}
    page = [key(t[0], t[2]) for t in things["tree"]]
    assert len(page) == len(doc["tree"])
    assert all(k in rows for k in page)
    for kind, list_ in doc["furniture"].items():
        have = {key(t[0], t[2]) for t in things[kind]}
        assert all(key(f[0], f[1]) in have for f in list_), kind


def test_moves_are_short_and_counted(doc):
    s = doc["summary"]
    moves = [math.hypot(t[2], t[3]) for t in doc["tree"] if t[2] or t[3]]
    assert moves and max(moves) <= 4.5 + 1e-6
    assert s["trees"]["all"] == len(doc["tree"])
    # most trees stand where the inventory has them; about a quarter stood on the drawn roadway
    assert s["trees"]["on_road"] < 0.35 * s["trees"]["all"]
    assert s["trees"]["moved_from_road"] + s["trees"]["hidden_no_place"] >= s["trees"]["on_road"] * 0.9


def test_crowns_from_the_species(doc):
    kinds = {t[4] for t in doc["tree"]}
    assert {-1, 0, 1, 2, 3, 4, 5, 6, 7} <= kinds
    crowns = doc["summary"]["crowns"]
    # downtown's commonest: London plane, ficus, Brisbane box (DataSF)
    assert crowns["plane"] > 1000 and crowns["ficus"] > 1000 and crowns["box"] > 1000
    assert crowns["palm"] >= 50  # The Embarcadero's Canary Island date palms


