# the car's place search finds a place by the words a spoken request uses (paid skill calls)
"""Gemini's real queries of the paid calls skill_live_x06_a and skill_live_x34_a found nothing: the small words of a
spoken request ("on", "by", "near") counted as words of the name. web/src/car/route.js ``placeIndex`` now ignores them
on both sides, and finds a place whose key words (2 or more) are all in the query, below a full match. Run with node
on the world's own place list and the tasks' own places; skipped without node or without the built place list."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLACES = ROOT / "experiments" / "world" / "city3d" / "data" / "route" / "places.json"
JS = """
import fs from "fs";
const { placeIndex } = await import(process.argv[2]);
const idx = placeIndex(JSON.parse(fs.readFileSync(process.argv[3], "utf8")));
idx.add(JSON.parse(process.argv[4]));
const out = {};
for (const q of JSON.parse(process.argv[5])) out[q] = idx.search(q, [700, -900]).slice(0, 3).map(p => p.name);
console.log(JSON.stringify(out));
"""
TASK_PLACES = [
    {"name": "Priya's office", "kind": "building", "xz": [604.0, -825.9]},
    {"name": "722 Montgomery Street", "kind": "building", "xz": [604.0, -825.9]},
    {"name": "Public Parking car park on 3rd Street by Harrison Street", "kind": "parking", "xz": [1152.72, 709.51]},
    {"name": "SFO Arrivals door 4", "kind": "place", "xz": [1956.09, 19220.71]},
]


def _search(tmp_path, queries):
    if not shutil.which("node") or not PLACES.is_file():
        pytest.skip("node or the built place list is missing")
    js = tmp_path / "search.mjs"
    js.write_text(JS)
    r = subprocess.run(["node", str(js), str(ROOT / "web" / "src" / "car" / "route.js"), str(PLACES), json.dumps(TASK_PLACES),
                        json.dumps(queries)], capture_output=True, text=True, timeout=120, check=True)
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_the_paid_queries_find_their_place(tmp_path):
    got = _search(tmp_path, ["Priya's office on Montgomery Street", "car park on Third Street by Harrison", "car park near Harrison"])
    assert got["Priya's office on Montgomery Street"][0] == "Priya's office"
    assert got["car park on Third Street by Harrison"][0].startswith("Public Parking car park")
    assert got["car park near Harrison"][0].startswith("Public Parking car park")


def test_a_full_match_still_comes_first(tmp_path):
    got = _search(tmp_path, ["722 Montgomery Street", "Priya's office"])
    assert got["722 Montgomery Street"][0] == "722 Montgomery Street"
    assert got["Priya's office"][0] == "Priya's office"


def test_a_one_word_name_is_not_found_by_a_longer_query(tmp_path):
    # (a single key word, "Office", must not match any query that holds it)
    got = _search(tmp_path, ["the office of my dentist on Pine Street"])
    assert all(n.lower() != "office" for n in got["the office of my dentist on Pine Street"])


def test_a_spoken_number_finds_its_digits(tmp_path):
    """(paid skill_live_x22_b) "door four" is "door 4"."""
    got = _search(tmp_path, ["SFO Arrivals, door four"])
    assert got["SFO Arrivals, door four"][0] == "SFO Arrivals door 4"
